"""Compare YouTube's visible companion with DIAL without changing either app."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


YOUTUBE = "com.google.android.youtube"
DIAL_SEARCH = (
    b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
    b'MAN: "ssdp:discover"\r\nMX: 2\r\n'
    b'ST: urn:dial-multiscreen-org:service:dial:1\r\n\r\n'
)
LOCAL_RANGES = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_local_xml(opener, url, peer):
    parsed = urllib.parse.urlsplit(url)
    address = ipaddress.ip_address(peer)
    if (
        parsed.scheme != "http"
        or parsed.hostname != peer
        or parsed.username is not None
        or parsed.password is not None
        or not any(address in network for network in LOCAL_RANGES)
    ):
        raise ValueError("DIAL URL outside the responding local device")
    with opener.open(url, timeout=2) as response:
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("DIAL response exceeds the probe limit")
        return response.headers, ET.fromstring(data)


def query_dial():
    peers = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.35)
        sock.sendto(DIAL_SEARCH, ("239.255.255.250", 1900))
        until = time.monotonic() + 4
        while time.monotonic() < until:
            try:
                payload, (peer, _) = sock.recvfrom(8192)
            except TimeoutError:
                continue
            for line in payload.decode("ascii", errors="replace").splitlines():
                if line.lower().startswith("location:"):
                    peers.add((peer, line.split(":", 1)[1].strip()))

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    result = []
    for peer, url in sorted(peers):
        device = {"nombre": "Dispositivo DIAL", "consulta": "Descripción DIAL"}
        try:
            headers, description = read_local_xml(opener, url, peer)
            device["nombre"] = description.findtext(".//{*}friendlyName", device["nombre"])[:100]
            base = headers.get("Application-URL")
            if base:
                device["consulta"] = "Estado de YouTube"
                parsed = urllib.parse.urlsplit(base)
                app_url = parsed._replace(path=parsed.path.rstrip("/") + "/YouTube", query="", fragment="").geturl()
                _, app = read_local_xml(opener, app_url, peer)
                device.update(
                    HTTP=200,
                    estado=app.findtext(".//{*}state", "desconocido")[:40],
                    identificador_expuesto=bool(app.findtext(".//{*}screenId")),
                )
            else:
                device["resultado"] = "Sin Application-URL"
        except urllib.error.HTTPError as error:
            device["HTTP"] = error.code
        except (OSError, ValueError, ET.ParseError):
            device["resultado"] = "Respuesta DIAL no utilizable"
        result.append(device)
    return result


def android_transport(dump):
    default = re.search(r"Active default network:\s*(\d+)", dump)
    if default:
        for line in dump.splitlines():
            if f"network{{{default[1]}}}" in line:
                transport = re.search(r"Transports:\s*([A-Z_|]+)", line)
                if transport:
                    return transport[1]
    return "desconocida"


def visible_companion(xml, target):
    labels = [
        f"{node.get('text', '')} {node.get('content-desc', '')}".strip().casefold()
        for node in xml.iter("node")
        if node.get("package") == YOUTUBE
    ]
    return {
        "youtube_visible": bool(labels),
        "televisor_visible": any(target.casefold() in label for label in labels),
        "panel_reproduciendo": any(label in ("reproduciendo", "now playing") for label in labels),
    }


class Moto:
    def __init__(self, adb, serial):
        self.command = [adb, "-s", serial, "shell"]

    def shell(self, *args):
        return subprocess.check_output(
            self.command + list(args), encoding="utf-8", errors="replace", stderr=subprocess.STDOUT, timeout=15
        )

    def transport(self):
        return android_transport(self.shell("dumpsys", "connectivity"))

    def wait_for(self, network, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if self.transport() == network:
                return True
            time.sleep(0.4)
        return False

    def hierarchy(self):
        path = f"/data/local/tmp/youfork-companion-{os.getpid()}.xml"
        try:
            self.shell("uiautomator", "dump", path)
            return ET.fromstring(self.shell("cat", path))
        finally:
            self.shell("rm", "-f", path)

    def sample(self, phase, target):
        return {"fase": phase, "red": self.transport(), **visible_companion(self.hierarchy(), target)}

    def open_device_panel(self):
        for node in self.hierarchy().iter("node"):
            if node.get("package") != YOUTUBE or node.get("content-desc", "").casefold() not in (
                "transmitir", "cast", "dispositivos", "devices"
            ):
                continue
            bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            if bounds:
                x1, y1, x2, y2 = map(int, bounds.groups())
                self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
                time.sleep(1.2)
                return True
        return False

    def youtube_playing(self):
        dump = self.shell("dumpsys", "media_session")
        return bool(
            re.search(
                r"package=com\.google\.android\.youtube(?=\s)(?:(?!package=)[\s\S]){0,2400}?"
                r"state=PlaybackState \{state=3,",
                dump,
            )
        )

    def compare_cellular(self, target):
        baseline = self.sample("Wi-Fi inicial", target)
        if baseline["red"] != "WIFI" or not (baseline["televisor_visible"] and baseline["panel_reproduciendo"]):
            return [baseline, {"resultado": "Primero deja visible el panel oficial con el televisor."}]
        if self.youtube_playing():
            return [baseline, {"resultado": "Pausa el reproductor del Moto antes de comparar."}]
        samples = [baseline]
        try:
            self.shell("svc", "wifi", "disable")
            if self.wait_for("CELLULAR", 10):
                samples.append(self.sample("Datos móviles, app abierta", target))
                self.shell("am", "force-stop", YOUTUBE)
                self.shell("monkey", "-p", YOUTUBE, "-c", "android.intent.category.LAUNCHER", "1")
                samples.append(self.sample("Datos móviles, app reabierta", target))
                if not samples[-1]["televisor_visible"] and self.open_device_panel():
                    samples.append(self.sample("Datos móviles, icono de dispositivos", target))
            else:
                samples.append({"resultado": "El Moto no activó datos móviles para la prueba."})
        finally:
            self.shell("svc", "wifi", "enable")
            restored = self.wait_for("WIFI", 16)
            print(json.dumps({"wifi_restaurado": restored}), file=sys.stderr, flush=True)
        if restored:
            samples.append(self.sample("Wi-Fi restaurado", target))
            if not samples[-1]["televisor_visible"] and self.open_device_panel():
                samples.append(self.sample("Wi-Fi restaurado, icono de dispositivos", target))
        return samples


def main():
    default_adb = (
        str(Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk/platform-tools/adb.exe")
        if os.name == "nt" and "LOCALAPPDATA" in os.environ
        else "adb"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dial", action="store_true", help="Consulta DIAL en la red de la computadora.")
    parser.add_argument("--serial", help="Serie ADB del teléfono para leer YouTube oficial.")
    parser.add_argument("--adb", default=default_adb)
    parser.add_argument("--target", default="Boxy Android TV")
    parser.add_argument("--compare-cellular", action="store_true", help="Desactiva Wi-Fi temporalmente y lo restaura.")
    args = parser.parse_args()
    if not (args.dial or args.serial) or (args.compare_cellular and not args.serial):
        parser.error("Indica --dial o --serial. --compare-cellular requiere --serial.")
    result = {}
    if args.dial:
        result["dial_local"] = query_dial()
    if args.serial:
        phone = Moto(args.adb, args.serial)
        result["moto"] = (
            phone.compare_cellular(args.target)
            if args.compare_cellular
            else [phone.sample("Estado actual", args.target)]
        )
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
