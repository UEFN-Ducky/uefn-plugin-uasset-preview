# UAsset Preview (UEFN-Ducky Store plugin)

Preview `.uasset` / `.umap` assets (thumbnails, materials, textures, StaticMesh 3D)
and standalone 3D model files (`.fbx`, `.glb`, …) inside the UEFN-Ducky panel.

Without this plugin installed, those files open as binary with an **Open Store**
link (plus View raw hex).

## What it shows

Everything is read from the asset's own file. With the island open in UEFN, pictures and sounds
come in full quality; without it, from what the file holds (its saved thumbnail, for example).

| Asset | Preview |
| --- | --- |
| Widget Blueprint | The widget, usable: hover and click buttons, play its animations with their sounds, flip the pages of a switcher, list its View Bindings. Verse and Blueprint logic is not run. |
| UI material | Drawn live by its own node graph, animated when it reads Time. A graph with a node `ui/umg/material.js` does not know keeps its thumbnail and says why. |
| Sound Wave, Sound Cue | Waveform and playback; a cue plays its Random, Modulator, Mixer, Concatenator and Delay nodes. |
| Static Mesh | 3D through UEFN's export, plus size, triangles, LODs, Nanite, collision and materials. |
| Niagara System | Its emitters, renderers, materials and inputs. CPU emitters play from their compiled scripts (experimental); GPU emitters are named, not played. |

### Editing a widget

`Edit` changes a widget's text, colours, sizes, position, padding, transform and picture; `Save`
writes them into the `.uasset`. Only the edited objects are rewritten and the result is checked
before the file is touched. With UEFN open, the widget is closed there first and loaded again
after. The version before each of the last 20 saves is kept in the app's data folder, and
`Undo save` puts it back, unless the widget was changed by something else since.

Not editable here: material parameters, and widgets that come from another Widget Blueprint
(open that one instead).

### Textures and meshes without UEFN

Their data is Oodle-compressed. It is only read when a module named `ooz` can be imported; none is
bundled, since the known one is GPL and this plugin is MIT.

## Develop

```bash
npm install
npm run build:ui
py scripts/build_zip.py
py scripts/release.py --publish --changelog "v1.0.0: initial extract from host"
```

Install/update only via **Settings → Store**.

Requires host app ≥ `min_app_version` in `plugin.json` (plugin-owned editor kinds +
plugin listener handler overlay).

## License

MIT. Copyright (c) 2026 Mindful Path Company, LLC. See [LICENSE](LICENSE).
