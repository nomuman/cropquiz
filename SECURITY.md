# Security

cropquiz runs locally and makes no network calls. Its privacy promise is
metadata stripping before a photo is embedded in shareable HTML.

If you find a metadata format that survives stripping (JPEG, PNG, WebP),
please report it with a minimal sample file. GIF comments and SVG content
are currently embedded as-is; do not share those if they may carry
private information.
