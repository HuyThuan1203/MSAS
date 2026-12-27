# MSAS iPhone app: build and install (V7, lane G4B)

## Status (read first)

| Item | State |
|---|---|
| Swift sources (`clients/ios/MSASCore`, `clients/ios/MSAS`, tests) | written |
| Compiled / `swift test` / `xcodebuild` | **BLOCKED here**: the authoring host is Windows without Swift, Xcode or a simulator. Nothing has been compiled or run. Expect first-build fixes. |
| CI workflow `.github/workflows/ios.yml` | written, **pending push**; it does not run until the owner pushes the branch |
| Real device, TestFlight, App Store | **BLOCKED**: need an Apple Developer account and signing |
| APNs push | **BLOCKED**: registration plumbing only (`PushRegistrar`, `NoopPushRegistrar`); no Apple credentials, no server sender |
| Device latency target <= 300 ms (event on server to pixels) | **not measured**; needs a device build and the server latency probe (`scripts/perf/v7_latency_probe.py`) |

## Layout

- `clients/ios/MSASCore`: Swift package with all non-UI logic (models, `SSEParser`, `LiveClient`, badge state machine, Keychain wrapper, endpoint policy, snapshot cache, viewport math). Testable with `swift test` on macOS or Linux.
- `clients/ios/MSAS`: SwiftUI app (Chart, Watchlist, Alerts, Settings). Canvas chart with the canonical palette (`#c6d2df`, no grid, white up body, `#66bb6a` 90% down body, black 60% borders, black wicks).
- `clients/ios/project.yml`: XcodeGen spec. Bundle id `com.example.msas` is a placeholder; no team id is stored.

## Prerequisites

macOS with Xcode 15 or newer (iOS 17 SDK), XcodeGen (`brew install xcodegen`), and a reachable MSAS service (see `DEPLOYMENT_AND_ROLLBACK.md`). No third-party Swift packages.

## Simulator

```
cd clients/ios/MSASCore && swift test
cd .. && xcodegen generate
xcodebuild build-for-testing -project MSAS.xcodeproj -scheme MSAS \
  -destination 'platform=iOS Simulator,name=iPhone 15' CODE_SIGNING_ALLOWED=NO
xcodebuild test-without-building -project MSAS.xcodeproj -scheme MSAS \
  -destination 'platform=iOS Simulator,name=iPhone 15' CODE_SIGNING_ALLOWED=NO
```
Or open `MSAS.xcodeproj` in Xcode and Run. In the app: Settings, enter the server URL (HTTPS, or `http://127.0.0.1:8080` for a local server), paste the token (stored in the Keychain), Connect.

## Server connection rules

- HTTPS is required. Plain `http` is accepted only for `localhost`, `127.0.0.1` and `::1`; a DEBUG-only flag (`allowInsecureDebug` in UserDefaults) relaxes this for development builds. The token is sent as `Authorization: Bearer`, never in the URL.
- A simulator reaches a server on the Mac at `http://127.0.0.1:<port>`. A physical phone needs the private network address of the service over HTTPS.
- After a disconnect the app resumes from the last event id; a `resync`, `history.reset`, `source.changed`, boot/lineage change or a missed candle index reloads the snapshot. The last snapshot is cached and always shown as "cached, not live".

## Owner steps for a device

1. Enrol in the Apple Developer Program; create an App ID for your own bundle id (replace `com.example.msas` in `project.yml`).
2. In Xcode, set your Team under Signing & Capabilities (do not commit team ids). Select the phone, Run.
3. TestFlight / App Store: archive, upload via Xcode Organizer or `xcrun altool`/Transporter, complete App Store Connect metadata and privacy answers (the app stores one token in the Keychain and a snapshot cache, and has no analytics).
4. Push notifications (optional): enable the Push Notifications capability, create an APNs key in the developer portal, store it on the server only (never in the repo), implement the device-registration endpoint, then replace `NoopPushRegistrar` and call `registerForRemoteNotifications()`. Telegram remains the supported alert channel until then.

## Known gaps

Not compiled; no UI tests; MH/ML lines come from the newest signal record that carries levels (display only, provisional like the web app); layer toggles are display only; no Dynamic Type audit on a device; VoiceOver labels are present but unverified.
