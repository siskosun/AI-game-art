"""Immutable, inspectable handoff bundles and bounded engine validation."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile

from PIL import Image, ImageChops

from .imaging import _load, _pivot, build_atlas, contact_sheet, inspect_image, sha256_file


_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_TARGETS = {"generic", "godot", "phaser"}


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _animation(spec: dict) -> dict | None:
    source = spec.get("animation")
    if not source:
        return None
    if not isinstance(source, dict):
        raise ValueError("Animation must be an object")
    columns, rows = source.get("columns", 1), source.get("rows", 1)
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in (columns, rows)) or columns * rows > 1024:
        raise ValueError("Animation grid must contain 1 to 1024 cells")
    if spec["width"] % columns or spec["height"] % rows:
        raise ValueError("Animation grid must divide the source dimensions exactly")
    count = source.get("frame_count") or columns * rows
    fps = source.get("fps", 12)
    name = source.get("name", "default")
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= columns * rows:
        raise ValueError("Invalid animation frame_count")
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not 0 < fps <= 120:
        raise ValueError("Animation fps must be greater than 0 and at most 120")
    if not isinstance(name, str) or not _SLUG.fullmatch(name):
        raise ValueError("Animation name must be a safe lowercase slug")
    if not isinstance(source.get("loop", True), bool):
        raise ValueError("Animation loop must be boolean")
    return {"columns": columns, "rows": rows, "frame_count": count, "fps": fps, "name": name,
            "loop": source.get("loop", True), "frame_width": spec["width"] // columns,
            "frame_height": spec["height"] // rows}


def _expand_animation_frames(atlas: dict, assets: list[dict]) -> dict:
    animations = []
    for asset in assets:
        animation = asset.get("animation")
        if not animation:
            continue
        source = atlas["frames"][asset["slug"]]["frame"]
        frame_keys = []
        for index in range(animation["frame_count"]):
            key = f"{asset['slug']}__{index:04d}"
            if key in atlas["frames"]:
                raise ValueError("An animation frame name conflicts with another asset slug")
            width, height = animation["frame_width"], animation["frame_height"]
            x = source["x"] + index % animation["columns"] * width
            y = source["y"] + index // animation["columns"] * height
            px, py = _pivot(asset["spec"])
            atlas["frames"][key] = {"frame": {"x": x, "y": y, "w": width, "h": height},
                                    "rotated": False, "trimmed": False,
                                    "spriteSourceSize": {"x": 0, "y": 0, "w": width, "h": height},
                                    "sourceSize": {"w": width, "h": height}, "pivot": {"x": px, "y": py}}
            frame_keys.append(key)
        animations.append({"key": f"{asset['slug']}-{animation['name']}", "type": "frame",
                           "frames": [{"key": "game-art", "frame": key} for key in frame_keys],
                           "frameRate": animation["fps"], "repeat": -1 if animation["loop"] else 0})
    atlas["frames"] = dict(sorted(atlas["frames"].items()))
    return {"anims": animations, "globalTimeScale": 1}


def _preview(project: dict, assets: list[dict]) -> str:
    payload = {"project": str(project.get("name", "Game art")), "assets": [
        {key: asset.get(key) for key in ("slug", "name", "file", "spec", "animation")}
        for asset in assets]}
    # JSON inside script is escaped for HTML as well as JavaScript parsing.
    data = json.dumps(payload, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>AI Game Art · 交付预览</title>
<style>
:root{color-scheme:dark;font-family:system-ui,sans-serif;background:#111b22;color:#f2eee5}body{margin:0;padding:32px}h1{margin:0 0 8px;font-size:28px}p{color:#a8b6bc;line-height:1.6}header{margin-bottom:24px}nav{display:flex;gap:20px;align-items:center;flex-wrap:wrap;margin:24px 0}select,button{font:inherit;padding:8px;background:#263843;color:#f2eee5;border:1px solid #53656d;border-radius:7px}label{display:flex;gap:8px;align-items:center}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:20px}article{padding:18px;border:1px solid #34444d;background:#1b2a33;border-radius:12px;overflow:hidden}h2{font-size:16px;margin:0 0 12px}.stage{height:320px;overflow:auto;display:flex;align-items:flex-start;padding:12px;background-color:#dedfd8;background-image:conic-gradient(#c9cec8 25%,transparent 0 50%,#c9cec8 0 75%,transparent 0);background-size:20px 20px;border-radius:7px}canvas{flex:none;display:block}small{display:block;color:#a9bbc2;margin-top:12px;line-height:1.6}.error{color:#ffb39b}.controls{margin-left:auto}input{accent-color:#d6ad70}
</style>
<header><h1 id="title"></h1><p>原始画布与锚点预览。可对照明暗背景检查边缘；此页面不代表人工视觉验收。</p></header>
<nav><label>缩放 <select id="scale"><option value="0.5">50%</option><option value="1" selected>100% 原生尺寸</option><option value="2">200%</option><option value="4">400%</option></select></label><label>背景 <select id="background"><option value="checker">棋盘格</option><option value="#f3f1e9">浅色</option><option value="#17212a">深色</option><option value="#ad756c">暖色场景</option></select></label><label><input type="checkbox" id="pivot" checked> 显示锚点</label><button id="play">暂停动画</button></nav>
<main class="grid" id="grid"></main>
<script>
const data = __DATA__;
document.querySelector('#title').textContent=data.project+' · 资产交付';
const views=[];let playing=true,elapsed=0,last=0;
for(const asset of data.assets){
 const article=document.createElement('article'),title=document.createElement('h2'),stage=document.createElement('div'),canvas=document.createElement('canvas'),info=document.createElement('small');
 title.textContent=asset.name||asset.slug;stage.className='stage';canvas.setAttribute('aria-label',asset.name||asset.slug);
 const a=asset.animation;canvas.width=a?a.frame_width:asset.spec.width;canvas.height=a?a.frame_height:asset.spec.height;
 canvas.style.imageRendering=asset.spec.pixel_art?'pixelated':'auto';
 info.textContent=canvas.width+' × '+canvas.height+' px · 锚点 '+(asset.spec.pivot||[.5,.5]).join(', ')+(a?' · '+a.frame_count+' 帧 / '+a.fps+' fps':' · 静态资产');
 stage.append(canvas);article.append(title,stage,info);document.querySelector('#grid').append(article);
 const image=new Image();image.onload=()=>{views.push({asset,canvas,image,stage});paint();};image.onerror=()=>{info.textContent='图片载入失败：'+asset.file;info.className='error';};image.src=asset.file;
}
function paint(){
 for(const {asset,canvas,image,stage} of views){
  const context=canvas.getContext('2d'),a=asset.animation,scale=Number(document.querySelector('#scale').value),bg=document.querySelector('#background').value;
  canvas.style.width=canvas.width*scale+'px';canvas.style.height=canvas.height*scale+'px';stage.style.backgroundImage=bg==='checker'?'':'none';stage.style.backgroundColor=bg==='checker'?'#dedfd8':bg;
  context.imageSmoothingEnabled=!asset.spec.pixel_art;context.clearRect(0,0,canvas.width,canvas.height);
  let frame=a?Math.floor(elapsed/1000*a.fps):0;if(a)frame=a.loop?frame%a.frame_count:Math.min(frame,a.frame_count-1);
  context.drawImage(image,a?frame%a.columns*a.frame_width:0,a?Math.floor(frame/a.columns)*a.frame_height:0,canvas.width,canvas.height,0,0,canvas.width,canvas.height);
  if(document.querySelector('#pivot').checked){const p=asset.spec.pivot||[.5,.5],x=p[0]*canvas.width,y=p[1]*canvas.height;context.strokeStyle='#ef4c9d';context.lineWidth=1;context.beginPath();context.moveTo(x-5,y);context.lineTo(x+5,y);context.moveTo(x,y-5);context.lineTo(x,y+5);context.stroke();}
 }
}
document.querySelectorAll('select,input').forEach(el=>el.addEventListener('change',paint));
document.querySelector('#play').addEventListener('click',e=>{playing=!playing;e.target.textContent=playing?'暂停动画':'播放动画';});
function tick(time){if(last&&playing)elapsed+=time-last;last=time;if(playing)paint();requestAnimationFrame(tick);}requestAnimationFrame(tick);
</script></html>
""".replace("__DATA__", data)


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _godot_files(project: dict, assets: list[dict], atlas: dict) -> dict[str, str]:
    """All native content is generated from bounded data, with no user script slots."""
    files: dict[str, str] = {}
    files["project.godot"] = f"""; Generated by AI Game Art. No plugins or user scripts.
config_version=5

[application]
config/name={_q(str(project.get('name', 'AI Game Art')))}
run/main_scene="res://preview.tscn"

[display]
window/size/viewport_width=1280
window/size/viewport_height=900
window/stretch/mode="canvas_items"

[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
environment/defaults/default_clear_color=Color(0.06, 0.10, 0.13, 1)
"""
    ext = []
    nodes = []
    x, y, row_height, content_width = 32, 100, 0, 1200
    for index, asset in enumerate(assets):
        key = asset["slug"]
        rect = atlas["frames"][key]["frame"]
        files[f"textures/{key}.tres"] = f"""[gd_resource type="AtlasTexture" load_steps=2 format=3]

[ext_resource type="Texture2D" path="res://atlas/atlas.png" id="1"]

[resource]
atlas = ExtResource("1")
region = Rect2({rect['x']}, {rect['y']}, {rect['w']}, {rect['h']})
filter_clip = true
"""
        animation = asset.get("animation")
        if animation:
            frame_resources, frames = [], []
            for frame in range(animation["frame_count"]):
                r = atlas["frames"][f"{key}__{frame:04d}"]["frame"]
                frame_resources.append(f'[sub_resource type="AtlasTexture" id="Frame{frame}"]\natlas = ExtResource("1")\nregion = Rect2({r["x"]}, {r["y"]}, {r["w"]}, {r["h"]})\nfilter_clip = true\n')
                frames.append('{"duration": 1.0, "texture": SubResource("Frame' + str(frame) + '")}')
            files[f"animations/{key}.tres"] = f'[gd_resource type="SpriteFrames" load_steps={animation["frame_count"] + 2} format=3]\n\n[ext_resource type="Texture2D" path="res://atlas/atlas.png" id="1"]\n\n' + '\n'.join(frame_resources) + '\n[resource]\nanimations = [{"frames": [' + ', '.join(frames) + '], "loop": ' + str(animation["loop"]).lower() + ', "name": &' + _q(animation["name"]) + ', "speed": ' + str(float(animation["fps"])) + '}]\n'
            ext.append(f'[ext_resource type="SpriteFrames" path="res://animations/{key}.tres" id="Asset{index}"]')
            width, height = animation["frame_width"], animation["frame_height"]
        else:
            ext.append(f'[ext_resource type="Texture2D" path="res://textures/{key}.tres" id="Asset{index}"]')
            width, height = asset["spec"]["width"], asset["spec"]["height"]
        cell_width, cell_height = max(width + 32, 220), height + 74
        if x > 32 and x + cell_width > 1200:
            x, y, row_height = 32, y + row_height + 24, 0
        px, py = _pivot(asset["spec"])
        node_type = "AnimatedSprite2D" if animation else "Sprite2D"
        node = f'[node name="Asset{index}" type="{node_type}" parent="Scroll/Content"]\nposition = Vector2({x + width * px}, {y + height * py})\noffset = Vector2({width * (.5 - px)}, {height * (.5 - py)})\ntexture_filter = {1 if asset["spec"].get("pixel_art") else 2}\n'
        if animation:
            node += f'sprite_frames = ExtResource("Asset{index}")\nanimation = &{_q(animation["name"])}\nautoplay = {_q(animation["name"])}\n'
        else:
            node += f'texture = ExtResource("Asset{index}")\n'
        nodes.append(node)
        nodes.append(f'[node name="Label{index}" type="Label" parent="Scroll/Content"]\noffset_left = {float(x)}\noffset_top = {float(y + height + 12)}\ntext = {_q(str(asset.get("name") or key) + " · " + str(width) + " × " + str(height))}\n')
        content_width = max(content_width, x + cell_width + 32)
        x += cell_width + 24
        row_height = max(row_height, cell_height)
    content_height = max(900, y + row_height + 32)
    files["preview.tscn"] = f'[gd_scene load_steps={len(ext) + 1} format=3]\n\n' + '\n'.join(ext) + f"""

[node name="ArtPreview" type="Control"]
layout_mode = 3
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
grow_horizontal = 2
grow_vertical = 2

[node name="Scroll" type="ScrollContainer" parent="."]
layout_mode = 1
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
grow_horizontal = 2
grow_vertical = 2

[node name="Content" type="Control" parent="Scroll"]
custom_minimum_size = Vector2({content_width}, {content_height})
layout_mode = 2

[node name="Title" type="Label" parent="Scroll/Content"]
offset_left = 32.0
offset_top = 24.0
theme_override_font_sizes/font_size = 24
text = {_q(str(project.get('name', 'Game art')) + ' · Native-scale review')}

""" + '\n'.join(nodes)
    return files


_PHASER_EXAMPLE = """// Use inside your Phaser scene; no remote scripts or API keys are needed here.
export function preloadArt() {
  this.load.atlas('game-art', 'atlas/atlas.png', 'atlas/atlas.json');
  this.load.animation('game-art-animations', 'animations.json');
}

export function createArt(frame, x, y) {
  // Atlas frame pivot is retained in the export. Set your game's origin deliberately.
  return this.add.sprite(x, y, 'game-art', frame);
}
// Load your project's installed Phaser version, then call preloadArt with scene context.
// For animated assets: sprite.play('<asset-slug>-<animation-name>').
"""


def export_bundle(destination: Path, project: dict, assets: list[dict], target: str) -> dict:
    if target not in _TARGETS:
        raise ValueError("Export target must be generic, godot or phaser")
    if not assets or len(assets) > 256:
        raise ValueError("Export requires 1 to 256 approved assets")
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Export destination is immutable and must not already exist")
    destination.parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix=".aiga-export-", dir=destination.parent))
    records, entries, used = [], [], set()
    try:
        (workspace / "assets").mkdir()
        for asset in sorted(assets, key=lambda a: a["slug"]):
            slug = asset["slug"]
            if not isinstance(slug, str) or not _SLUG.fullmatch(slug) or slug.casefold() in used:
                raise ValueError("Each exported asset requires a unique safe lowercase slug")
            used.add(slug.casefold())
            source = Path(asset["path"])
            if source.is_symlink() or not source.is_file():
                raise ValueError("Asset source must be a regular file, not a symbolic link")
            digest = sha256_file(source)
            if not _HASH.fullmatch(asset.get("sha256", "")) or digest != asset["sha256"]:
                raise ValueError("Asset source hash does not match its approved output")
            spec = json.loads(_json(asset["spec"]))
            _pivot(spec)
            qa = inspect_image(source, spec)
            if not qa["passed"]:
                raise ValueError(f"Asset {slug} fails technical checks")
            with Image.open(source) as image:
                if image.format != "PNG":
                    raise ValueError("Export expects normalized PNG output")
            filename = f"assets/{slug}.png"
            shutil.copyfile(source, workspace / filename)
            record = {"id": str(asset["id"]), "slug": slug, "name": str(asset.get("name", slug)),
                      "file": filename, "sha256": digest, "spec": spec,
                      "animation": _animation(spec), "provenance": asset.get("provenance", {}),
                      "technical_check": qa, "visual_approval": "recorded_in_provenance_not_verified_by_exporter"}
            records.append(record)
            entries.append({"id": slug, "slug": slug, "name": record["name"], "path": workspace / filename, "spec": spec})
        atlas = build_atlas(entries, workspace / "atlas", max_size=8192)
        animations = _expand_animation_frames(atlas, records)
        (workspace / "atlas/atlas.json").write_text(_json(atlas), encoding="utf-8")
        _write(workspace / "animations.json", _json(animations))
        contact_sheet(entries, workspace / "contact-sheet.png")
        safe_project = {key: project.get(key) for key in ("id", "name", "brief", "active_style_id")}
        _write(workspace / "preview.html", _preview(safe_project, records))
        if target == "godot":
            for filename, content in _godot_files(safe_project, records, atlas).items():
                _write(workspace / filename, content)
        if target == "phaser":
            _write(workspace / "phaser-example.js", _PHASER_EXAMPLE)
        _write(workspace / "README.txt", "AI Game Art export\n\nOpen preview.html for an offline native-size/animation preview.\n" +
               ("Open project.godot in Godot 4. Headless validation checks import and scene startup, not artistic quality.\n" if target == "godot" else "") +
               ("Use atlas/atlas.json and animations.json with your installed Phaser runtime. See phaser-example.js. No Phaser runtime is bundled.\n" if target == "phaser" else "") +
               "Source output bytes, pinned specs, review provenance and SHA-256 file inventory are in manifest.json.\nHashes detect changes, not authorship. Keep the project database and original attempts for complete history.\n")
        inventory = [{"path": path.relative_to(workspace).as_posix(), "sha256": sha256_file(path), "bytes": path.stat().st_size}
                     for path in sorted(workspace.rglob("*")) if path.is_file()]
        manifest = {"schema_version": 1, "generator": "ai-game-art/0.1.0", "target": target,
                    "created_at": datetime.now(timezone.utc).isoformat(), "project": safe_project,
                    "assets": records, "files": inventory,
                    "acceptance": {"technical": "passed", "visual": "see_asset_review_provenance", "engine": "not_run"}}
        _write(workspace / "manifest.json", _json(manifest))
        # The directory only becomes visible at its final name once all content exists.
        if destination.exists():
            raise FileExistsError("Export destination appeared during build")
        workspace.rename(destination)
        return manifest
    except BaseException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise


def _safe_relative(value: object) -> str:
    if not isinstance(value, str) or "\\" in value or not value or ":" in value:
        raise ValueError("Invalid relative export path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(part in {".", ".."} for part in relative.parts) or relative.as_posix() != value:
        raise ValueError("Unsafe export path")
    return value


def _verify_structure(path: Path, target: str) -> tuple[dict, dict, list[dict]]:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Export directory must be a real directory")
    manifest_path = path / "manifest.json"
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Invalid manifest file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("target") != target:
        raise ValueError("Manifest schema or target mismatch")
    if not isinstance(manifest.get("files"), list) or len(manifest["files"]) > 2048:
        raise ValueError("Invalid file inventory")
    expected, folded = set(), set()
    for entry in manifest["files"]:
        relative = _safe_relative(entry["path"])
        if relative in expected or relative.casefold() in folded or relative == "manifest.json":
            raise ValueError("Duplicate file inventory entry")
        expected.add(relative)
        folded.add(relative.casefold())
        file = path / relative
        if file.is_symlink() or any(parent.is_symlink() for parent in file.parents if parent != path.parent) or not file.is_file():
            raise ValueError("Missing file or symbolic link in export")
        if not _HASH.fullmatch(entry.get("sha256", "")) or sha256_file(file) != entry["sha256"] or file.stat().st_size != entry["bytes"]:
            raise ValueError(f"File integrity mismatch: {relative}")
    actual = set()
    for file in path.rglob("*"):
        if file.is_symlink():
            raise ValueError("Export contains a symbolic link")
        if file.is_file():
            actual.add(file.relative_to(path).as_posix())
    if actual != expected | {"manifest.json"}:
        raise ValueError("Export contains unrecorded or missing files")
    assets = manifest.get("assets")
    if not isinstance(assets, list) or not 1 <= len(assets) <= 256:
        raise ValueError("Invalid manifest assets")
    slugs = set()
    for asset in assets:
        slug = asset.get("slug")
        if not isinstance(slug, str) or not _SLUG.fullmatch(slug) or slug in slugs:
            raise ValueError("Invalid or duplicate manifest asset slug")
        slugs.add(slug)
        if asset.get("file") != f"assets/{slug}.png" or asset["file"] not in expected:
            raise ValueError("Unexpected asset filename")
        if sha256_file(path / asset["file"]) != asset.get("sha256"):
            raise ValueError("Source asset does not match manifest")
        if not inspect_image(path / asset["file"], asset["spec"])["passed"]:
            raise ValueError("Exported asset fails technical checks")
        _pivot(asset["spec"])
        if _animation(asset["spec"]) != asset.get("animation"):
            raise ValueError("Animation metadata differs from source spec")
    atlas_path = path / "atlas/atlas.png"
    atlas = json.loads((path / "atlas/atlas.json").read_text(encoding="utf-8"))
    if atlas.get("meta", {}).get("image") != "atlas.png" or atlas.get("meta", {}).get("format") != "RGBA8888":
        raise ValueError("Atlas image or format metadata is invalid")
    with Image.open(atlas_path) as raw:
        if raw.format != "PNG" or raw.width > 8192 or raw.height > 8192:
            raise ValueError("Atlas has invalid dimensions or format")
        image = raw.convert("RGBA")
        if atlas.get("meta", {}).get("size") != {"w": image.width, "h": image.height}:
            raise ValueError("Atlas dimensions do not match metadata")
        expected_frames = set()
        for asset in assets:
            key = asset["slug"]
            expected_frames.add(key)
            entry = atlas["frames"][key]
            rect = entry["frame"]
            if any(isinstance(rect[k], bool) or not isinstance(rect[k], int) for k in ("x", "y", "w", "h")):
                raise ValueError("Invalid atlas frame coordinates")
            x, y, width, height = (rect[k] for k in ("x", "y", "w", "h"))
            if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.width or y + height > image.height:
                raise ValueError("Atlas frame exceeds canvas")
            if (width, height) != (asset["spec"]["width"], asset["spec"]["height"]):
                raise ValueError("Atlas frame dimensions do not match source")
            source = _load(path / asset["file"])
            # Compare all RGBA channels: alpha-only bbox would miss invisible-color corruption.
            difference = ImageChops.difference(source, image.crop((x, y, x + width, y + height)))
            if any(channel.getbbox() for channel in difference.split()):
                raise ValueError("Atlas pixels differ from source output")
            if entry.get("rotated") is not False or entry.get("trimmed") is not False:
                raise ValueError("Unexpected atlas rotation or trimming")
            if entry.get("spriteSourceSize") != {"x": 0, "y": 0, "w": width, "h": height} or entry.get("sourceSize") != {"w": width, "h": height}:
                raise ValueError("Atlas source canvas metadata differs from source")
            px, py = _pivot(asset["spec"])
            if entry.get("pivot") != {"x": px, "y": py}:
                raise ValueError("Atlas pivot differs from source spec")
            if asset.get("animation"):
                expected_frames.update(f"{key}__{i:04d}" for i in range(asset["animation"]["frame_count"]))
        if set(atlas["frames"]) != expected_frames:
            raise ValueError("Atlas frame inventory mismatch")
    reconstructed = json.loads(json.dumps(atlas))
    for key in list(reconstructed["frames"]):
        if key not in slugs:
            del reconstructed["frames"][key]
    animations = _expand_animation_frames(reconstructed, assets)
    if reconstructed != atlas or json.loads((path / "animations.json").read_text(encoding="utf-8")) != animations:
        raise ValueError("Animation frames or timing metadata differ from source")
    checks = [{"name": "file_integrity", "passed": True, "message": f"Verified {len(expected)} files"},
              {"name": "atlas_readback", "passed": True, "message": "Frame pixels, source dimensions, pivots and animation metadata match"}]
    if target == "godot":
        generated = _godot_files(manifest["project"], assets, atlas)
        native_files = {name for name in expected if name.endswith((".gd", ".gdc", ".gdextension", ".tscn", ".scn", ".tres", ".res")) or name == "project.godot"}
        if native_files != set(generated):
            raise ValueError("Unexpected executable or native project content")
        for relative, text in generated.items():
            if (path / relative).read_text(encoding="utf-8") != text:
                raise ValueError("Native project was modified; only generated script-free projects may be executed")
        checks.append({"name": "safe_native_project", "passed": True, "message": "Native resources exactly match script-free templates"})
    return manifest, atlas, checks


def verify_export_integrity(path: Path, target: str) -> dict:
    """Verify the complete immutable inventory without launching an engine."""
    manifest, _, _ = _verify_structure(Path(path), target)
    return manifest


def validate_export(path: Path, target: str) -> dict:
    """Validate a handoff; only Godot currently runs an actual engine."""
    path = Path(path)
    result = {"status": "failed", "engine": target, "structural": "failed", "checks": [], "log": "",
              "visual_review": "not_performed", "scope": "bundle integrity and native preview scene startup",
              "validated_at": datetime.now(timezone.utc).isoformat()}
    if target not in _TARGETS:
        result["log"] = "Unknown target"
        return result
    try:
        manifest, atlas, checks = _verify_structure(path, target)
        result.update(structural="passed", checks=checks)
    except (OSError, ValueError, KeyError, TypeError, Image.DecompressionBombError) as exc:
        result["checks"].append({"name": "structure", "passed": False, "message": str(exc)})
        result["log"] = str(exc)
        return result
    if target == "generic":
        result.update(status="passed", engine_execution="not_applicable", scope="portable bundle integrity and frame readback")
        return result
    if target == "phaser":
        result.update(status="unavailable", engine_execution="unavailable", log="Atlas and animation structure passed. Phaser runtime execution is not configured; import in your game for acceptance.")
        return result
    executable = os.environ.get("AIGA_GODOT_BIN") or shutil.which("godot") or shutil.which("godot4")
    if not executable:
        result.update(status="unavailable", engine_execution="unavailable", log="Godot 4 is not installed; set AIGA_GODOT_BIN to an editor executable.")
        return result
    # Import happens in an isolated COPY: the immutable export never gains .godot caches.
    # Only the generated script-free Godot files and required images are copied.
    with tempfile.TemporaryDirectory(prefix="aiga-godot-check-") as temporary:
        check_path = Path(temporary)
        native = _godot_files(manifest["project"], manifest["assets"], atlas)
        for relative, text in native.items():
            _write(check_path / relative, text)
        (check_path / "atlas").mkdir()
        shutil.copyfile(path / "atlas/atlas.png", check_path / "atlas/atlas.png")
        environment = os.environ.copy()
        environment["GODOT_SILENCE_ROOT_WARNING"] = "1"
        environment["NO_COLOR"] = "1"
        log_parts = []
        commands = [("native_import", [executable, "--headless", "--path", str(check_path), "--editor", "--import"]),
                    ("native_scene", [executable, "--headless", "--path", str(check_path), "--quit-after", "3"])]
        for name, command in commands:
            try:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=45, env=environment, check=False)
                output = (completed.stdout + completed.stderr)[-16000:]
                output = re.sub(r"\x1b\[[0-9;]*m", "", output).replace(str(check_path), "<validation-project>")
                version = re.search(r"Godot Engine v([^\s]+)", output)
                if version:
                    result["engine_version"] = version.group(1)
                passed = completed.returncode == 0 and not re.search(r"(^|\n)(?:SCRIPT ERROR:|ERROR:|Parse Error:)", output)
                log_parts.append(f"[{name}] exit={completed.returncode}\n{output}")
                result["checks"].append({"name": name, "passed": passed, "exit_code": completed.returncode,
                                         "message": "Godot completed" if passed else "Godot reported an error"})
                if not passed:
                    result.update(status="failed", engine_execution="failed", log="\n".join(log_parts))
                    return result
            except FileNotFoundError:
                result.update(status="unavailable", engine_execution="unavailable", log="Configured Godot executable was not found")
                return result
            except (OSError, subprocess.TimeoutExpired) as exc:
                result.update(status="failed", engine_execution="failed", log="\n".join(log_parts) + f"\n{name}: {type(exc).__name__}")
                return result
        result.update(status="passed", engine_execution="passed", log="\n".join(log_parts))
        return result
