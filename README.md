# Seashore catalog
Content metadata for the ClamOS Seashore app.
## Portmaster art

This repo pulls links to game art from keyless sources:

- **Steam**: `clienticon` desktop icon, `library_hero.jpg`, and `logo.png`
- **itch.io**: square game favicon, first non-GIF screenshot as hero, `og:image` fallback
- **GOG**: product API icon, background hero, product logo
- **PortMaster ports**: square `cover`/`screenshot` images and hero covers from the PortMaster-New port folders when no store page is linked

Image bytes are not hosted here, Seashore downloads them from the original
CDNs on demand.