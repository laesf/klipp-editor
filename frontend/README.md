# Klipp desktop client

This folder contains the React and Tauri desktop client. The root [README](../README.md) has the development, local build, and release instructions for Windows and macOS.

During `tauri dev`, Rust launches the Python API from `../backend`. Release installers include a platform-native sidecar, so end users do not need Python or Node.js installed.
