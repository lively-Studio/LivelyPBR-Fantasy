# LivelyPBR:Fantasy

LivelyPBR:Fantasy is a PBR resource pack for Minecraft Java 26.3 that adds a same-color-family outline to every block, enhancing block readability, depth, and visual atmosphere while preserving the game's original (Vanilla) aesthetic.

Built upon the visual foundation of Vanilla Minecraft, it applies a subtle hue-matched border to each block face and generates full labPBR 1.3 channels — normals, material AO, POM height, perceptual smoothness, F0/metal IDs, porosity/SSS, and emission — making the game world feel more vivid, dimensional, and natural. It offers excellent performance with Iris Shaders, while the outline enhancement itself works perfectly fine without any shader installed.

It is the ideal choice for players who want sharper block definition and upgraded visuals without losing the classic Vanilla feel — delivering a more pleasing visual experience whether you are playing Survival, building, or exploring.

This resource pack is open-source under the GPL-3.0 license; feel free to visit the GitHub repository to view the source code or submit feedback.

Created by Lively-Studio; further updates and optimizations are planned for the future.

# LivelyPBR:Fantasy

LivelyPBR:Fantasy 是一款为 Minecraft Java 26.3 打造的 PBR 材质包，为每个方块加上与自身同色系的描边，在保持原版（Vanilla）美学风格的同时，提升方块辨识度、立体效果与视觉氛围。

该资源包基于原版 Minecraft 的视觉基础，为方块表面施加一层同色系的细腻边框，并生成完整的 labPBR 1.3 通道——法线、材质 AO、POM 高度、感知平滑度、F0/金属 ID、孔隙率/次表面散射与自发光——使游戏世界更显生动、立体而自然。它在 Iris 光影下性能表现出色，而描边增强本身不装光影也能正常生效。

对于那些既想让方块轮廓更清晰、提升画质，又不愿失去经典原版风味的玩家来说，它是理想之选——无论你是进行生存、建筑还是探索，它都能带来更赏心悦目的视觉享受。

本资源包基于 GPL-3.0 许可证开源；欢迎访问 GitHub 仓库查看源代码或提交问题反馈。

由 Lively-Studio 制作；未来计划进行更多更新与优化。

---

## Installation / 安装

1. Install [Iris Shaders](https://irisshaders.dev/) (required for the PBR channels; the outlines work without it).
   / 安装 [Iris Shaders](https://irisshaders.dev/)（PBR 通道需要它，描边不装也能看）。
2. Download `LivelyPBR-Fantasy-26.3.zip` from the [latest Release](../../releases/latest).
   / 从[最新 Release](../../releases/latest) 下载 `LivelyPBR-Fantasy-26.3.zip`。
3. Place the zip into `.minecraft/resourcepacks` (or the equivalent folder of your launcher).
   / 把 zip 放进 `.minecraft/resourcepacks`（或你启动器对应的资源包目录）。
4. Enable it in-game under Options → Resource Packs, then enable a compatible shader pack under Options → Video Settings → Shaders.
   / 在游戏内「选项 → 资源包」启用，再到「选项 → 视频设置 → 光影」启用兼容的光影包。

> Requires Minecraft Java 26.3. The pack declares `pack_format=97` with `min_format=[69,0]` / `max_format=[97,1]`.
> / 适用于 Minecraft Java 26.3，声明 `pack_format=97`，`min_format=[69,0]` / `max_format=[97,1]`。

## What's inside / 包含内容

- **Outlined albedo** — a 1px hue-matched border around the tile perimeter of full blocks, derived from each block's own average color. Sprite-shaped decorations (lanterns, torches, small mushrooms, flowers, crops, saplings, vines, coral plants, etc.) are left completely untouched — their albedo is byte-identical to vanilla — so no details are lost. They still receive full labPBR channels.
- **labPBR 1.3 channels** — `_n` (normal + material AO + POM height), `_s` (smoothness + F0/metal ID + porosity/SSS + emission), `_e` (OptiFine emissive) where applicable.
- **Animation support** — frame layout (vertical or horizontal strips) is detected per texture; fBm noise, blur and normals are generated independently inside each frame so nothing bleeds across frame boundaries. Original `.png.mcmeta` is copied to the albedo AND to every generated channel, so base textures and PBR maps animate in sync (all 105 vanilla animation definitions are preserved).
- **Biome tint baked in** — grass, leaves and water colors are applied at generation time.

## Building from source / 从源码构建

The generator reads textures directly from a local Minecraft client jar — no Mojang assets are stored in this repository.

```bash
python3 generate_pack.py
```

Requirements: Python 3.10+, `numpy`, `Pillow`. By default the script looks for:

```
~/Library/Application Support/minecraft/versions/26.3/26.3.jar
```

Edit the `JAR` constant near the top of `generate_pack.py` if your installation lives elsewhere. Output goes to `build/full/` and `output/LivelyPBR-Fantasy-26.3.zip`.

`preview.png` and `pack.png` show, respectively, a 4-column albedo/normal/smoothness/PBR-lit comparison and the 64×64 pack icon.

## License & credits / 许可与致谢

- The generator script and this project are licensed under [GPL-3.0](LICENSE).
- **Minecraft textures, Programmer Art and all game assets are © Mojang Studios.** This repository intentionally contains **no** Mojang texture files; the generator extracts them from your own local Minecraft installation. The compiled zip in the Release is provided for convenience and includes textures derived from those assets — they remain the property of Mojang and are distributed under the Minecraft Usage Guidelines.
- Created by **Lively-Studio**.
