---
status: accepted
---
# GitHub reads only allowlisted owners and repositories

The GitHub source reads only PRs updated within the window, and only in the `owners` or `owner/repo` entries listed in its config. It never reads "every repository the token can see". The token reaches employer and third-party repositories beyond the work being measured, so the allowlist bounds both the API calls and the data.
