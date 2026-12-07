# Native panel product tour

The tour uses the shipped `web/native-panel.js`, a UniFi VPN navigation shell,
and entirely illustrative API responses. The HTML demo never contacts a gateway,
subscription URL or remote server. Buttons modify only its in-memory examples.

## Scenes

1. Connections, the five-minute latency chart and 24-hour Health Check.
2. Automatic server selection and the candidate pool.
3. Subscription editing and management.
4. Candidate checks in progress.
5. Ranked results with protocol, transport, security and latency.
6. Bulk policy reassignment with a review of the proposed changes.
7. Connection and recovery events.
8. Monitoring settings and installed versions.

All screenshots are captured from Chromium at **1440 × 1080**. The native left
VPN menu stays visible in every frame. The GIF uses the original screenshot
dimensions and a shared palette, with no text overlays or image scaling.

## Rebuild

The **Render native panel product tour** GitHub Actions workflow produces the
interactive HTML, a separate HTML mockup for each scene, PNG screenshots and the
animated GIF in its `hiddify-panel-tour` artifact.

To render locally with Node.js, Python and Chromium dependencies installed:

```bash
npm install --no-save react@18.3.1 react-dom@18.3.1 playwright@1.56.1
npx playwright install --with-deps chromium
python3 -m pip install Pillow==11.3.0
node scripts/render_panel_tour.js
python3 scripts/assemble_panel_gif.py
```

Open `dist/panel-tour/index.html` directly in a browser. The `html` subdirectory
contains one ready-to-open mockup per scene; `screenshots` contains the PNGs.
The generated files are presentation assets and are not installed on a gateway.
