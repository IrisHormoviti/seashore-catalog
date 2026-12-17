# Seashore catalog
Content metadata for the ClamOS Seashore app.

## Clam catalog

`Games/<id>/` and `Applets/<id>/` are hishell-style bundle entries. Each
folder carries a `.directory` with the normal hishell sections and a
`[Seashore]` section with download metadata:

```ini
[Seashore]
Type = Clam-Game
Id = dungeon-seed
Version = 0.1
Author = Iris Hormoviti
Description = A cute little dungeon crawler for the Nintendo DS.
Size = 1 MB
Downloads = N/A
SourceUrl = https://example.com/game.nds
Archive = none
Md5 = ...
```

`Archive` is `none`, `tar.gz` or `zip`. `SourceUrl` points at the download,
not at a hosted copy in this repo. `index.json` is generated from these folders
by `scripts/build_index.py`; do not edit it by hand.

## Portmaster art

This repo pulls links to game art from keyless sources:

- **Steam**: `clienticon` desktop icon, `library_hero.jpg`, and `logo.png`
- **itch.io**: square game favicon, first non-GIF screenshot as hero, `og:image` fallback
- **GOG**: product API icon, background hero, product logo
- **PortMaster ports**: square `cover`/`screenshot` images and hero covers from the PortMaster-New port folders when no store page is linked

Image bytes are not hosted here, Seashore downloads them from the original
CDNs on demand.
