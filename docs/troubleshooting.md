# Troubleshooting

[← Back to README](../README.md)

## Instagram

Instagram frequently blocks automated downloads. Pick-a-Recipe installs `yt-dlp[curl-cffi]` for browser impersonation, which is required for most public reels.

If a job still fails with **"Instagram blocked the download"** (yt-dlp's own
message is "Instagram sent an empty media response"):

1. **Update** to the latest Docker image or reinstall: `pip install "yt-dlp[curl-cffi]"`. A new `yt-dlp` release reaches the image within a day or so (see [yt-dlp updates](deployment.md#yt-dlp-updates)); restarting the container also upgrades it in place.
2. **Confirm the reel opens** in a private/incognito browser window (not logged in). If it does not, the post is private — upload a `cookies.txt` (next step).
3. **Upload cookies** in Settings → Video Downloads (export from your browser while logged into `instagram.com`).

This is an upstream Instagram/yt-dlp limitation, not a bug in the recipe extraction itself. See [yt-dlp issue #17074](https://github.com/yt-dlp/yt-dlp/issues/17074) for background.
