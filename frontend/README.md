# Klipp desktop client

This folder contains the React and Tauri desktop client. [docs/development.md](../docs/development.md) has the development and local build instructions for Windows and macOS, and [docs/releasing.md](../docs/releasing.md) the release process.

During `tauri dev`, Rust launches the Python API from `../backend`. Release installers include a platform-native sidecar, so end users do not need Python or Node.js installed.
