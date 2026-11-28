# Security policy

## Supported versions

Security fixes go into the latest release. Older versions are not maintained separately.

## Reporting a vulnerability

Report it privately through GitHub: on this repository's **Security** tab, choose **Report a vulnerability**. Please do not open a public issue for it, and do not include personal videos or logs that you would not want to share.

Include the Klipp version, the operating system and the steps to reproduce. You will get a reply through the same report.

## Scope

Klipp runs locally. Its engine listens only on the loopback interface and accepts requests only with a token created for each session. Its only network access is the download of speech models from Hugging Face at pinned revisions, checked against SHA-256 digests. Reports about these boundaries, about the installers, and about how Klipp reads untrusted video files are all in scope.
