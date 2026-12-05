# MSAS macOS distribution

1. Use a native Apple Silicon Mac for the `arm64` image and a native Intel Mac for the `x86_64` image. Install Xcode tools, CMake, Python 3.12, Node.js and the pinned packaging dependencies in the macOS workflow.
2. On the signing Mac, add a Developer ID Application certificate and its private key to Keychain. Set up a local `notarytool` Keychain profile using your organization's Apple Developer credentials. Keep private keys and credentials in the signing environment.
3. From a clean source checkout, run the build for each architecture:

   ```sh
   python scripts/build_desktop_macos.py --notarize \
     --signing-identity "Developer ID Application: Organization (TEAMID)" \
     --notary-profile MSAS_NOTARY
   ```

4. The script signs the app and its nested code, signs the image, submits it to Apple, staples and validates the ticket, assesses the copied app with Gatekeeper, and exercises replay and the simulated live chart. The release directory receives the DMG and SHA-256 only after these steps pass. Check `provider-test.json` for public exchange availability on that network. If submission fails, review the notarization report or the Apple notary log before another build.

The GitHub workflow exercises the ad-hoc candidate and records Gatekeeper's rejection. It uploads the reports only. For a reported malware alert, preserve the complete alert and verify the delivered file's SHA-256 against provenance before investigating the affected package.
