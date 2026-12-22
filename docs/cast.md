# Casting

AudioVerse Native does not register Cast discovery, controls, or its Android channel. This page describes upstream YouPipe.

## YouFork TV companion

YouTube's official companion can detect its TV player when both devices use the same account. AudioVerse TV loads YouTube's TV web client, so the official Android app can recognize it. YouTube's documented Data API does not expose that active companion session.

YouFork's experimental companion uses the TV's explicit **Link with TV code** flow. The user enters the code once and YouFork stores the resulting screen identifier in secure storage. On foreground startup it reconnects to the linked screen and listens for the active video's state. A bottom sheet is available from the top bar and the mobile player and controls only the TV. Playback continues on the TV when the sheet closes. The screen identifier is independent of the Google login and can be forgotten from the sheet.

The protocol is undocumented and compatibility must be verified on the target TV. A public oEmbed lookup supplies title and channel when available. The companion needs a fresh code if the link is revoked from the TV.

The **Find TVs on Wi-Fi** button lists DIAL devices that answer the local search. A user can select a TV that reports a running YouTube session with an identifier. Other devices appear with the reason they cannot be linked. This lookup uses a per-request HTTP exception for the verified LAN peer because DIAL device endpoints use plain HTTP.

References: [YouTube companion](https://support.google.com/youtube/answer/7640706?co=GENIE.Platform%3DAndroid) and [Lounge protocol observations](https://pypi.org/project/ytlounge/).

For an on-device comparison, run `python tool/probe_tv_companion.py --dial --serial <adb-serial>` with YouTube open on the phone. The probe inspects the official app's visible panel and queries the DIAL devices the computer can discover. It reports whether a screen identifier is present. Use `--compare-cellular` only when the phone may briefly lose Wi-Fi. It checks the panel over cellular before and after reopening YouTube and restores Wi-Fi in a cleanup step. A LAN result alone does not establish whether the same-account feature uses DIAL.

## Upstream Cast

Ported from YouPipe Music (see its `docs/cast.md` for the protocol details) and adapted for video.

- **Devices:**
  - **Chromecast** through the Google Cast SDK with the Default Media Receiver (`CastChannel.kt`, `CastOptionsProvider.kt`). Discovery is active while the app is in the foreground.
  - **DLNA/UPnP TVs** through SSDP discovery and SOAP AVTransport (`lib/player/dlna.dart`). The DIDL class is `object.item.videoItem.movie`.
- **The relay (`CastProxy.kt`):**
  - **Why:** receivers can't fetch googlevideo URLs, which are bound to the phone, so the phone serves the video on the LAN: `http://<phone-ip>:<port>/a/<token>`.
  - **What it serves:**
    - a downloaded file, at its own quality;
    - otherwise YouTube's **muxed MP4 (360p)**, fetched in 1 MB ranges with the matching User-Agent.

    A muxed file is used because every receiver can play a single progressive file, while a DASH pair would need the receiver to fetch both streams.
  - A Wi-Fi lock and wake lock are held while casting.
- **The bridge (`castBridgeProvider`, `lib/features/cast/cast_feature.dart`):**
  - **On connect:** the current video loads on the receiver at the phone's position, and the phone pauses.
  - **New videos** (a tap, the queue, autoplay) go to the receiver.
  - **When the receiver finishes**, the queue or autoplay continues.
  - **On disconnect,** the phone seeks to where the TV was.
- **UI:**
  - The Cast button (top bar, player) only shows when devices are found.
  - The sheet lists Chromecasts and DLNA TVs, with volume and Disconnect.
  - While casting, the player shows "Playing on …" with play/pause and seek, and the mini player's button drives the receiver.
- **Status:** DLNA checked on 2026-10-04 with the user's smart TV: discovery, playback (the position advances), pause from the phone, and Disconnect handing playback back to the phone. Chromecast not tried (none on the network). The TV opens the relayed stream several times while starting ("connection reset" in the `YouPipeCastProxy` log), which is normal.
- **Better quality later:** 360p comes from the muxed stream. Higher quality would need the relay to serve a DASH manifest (Chromecast supports DASH) or to mux on the fly.
