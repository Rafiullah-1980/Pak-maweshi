# Pak Maweshi Server (Android app)

Two big buttons that start / stop the Pak Maweshi server running in Termux (`~/pm-new`),
and a live status line (checks `http://127.0.0.1:8791/api/ping`).

One-time setup in Termux:

    mkdir -p ~/.termux
    echo "allow-external-apps=true" >> ~/.termux/termux.properties
    termux-reload-settings

Then open the app, tap Start, and allow the "Run commands in Termux" permission.
The APK is built by GitHub Actions (`.github/workflows/build-apk.yml`) and published under Releases.
