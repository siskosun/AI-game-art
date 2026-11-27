"""Original deterministic icon recipes. These images are code drawings, not AI."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageColor, ImageDraw

from .base import GenerationRequest, GenerationResult, ProviderError, save_output, validate_request

RECIPES = ("potion", "gem", "coin", "shield", "star", "lantern", "envelope", "leaf", "mushroom", "chest", "key")
DEFAULT_PALETTE = ("#68b8a7", "#f3ba61", "#fff0c9", "#263f48")


def _shade(color: str, factor: float) -> tuple[int, int, int, int]:
    rgb = ImageColor.getrgb(color)
    return (*[min(255, max(0, round(v * factor))) for v in rgb[:3]], 255)


def _star(cx, cy, outer, inner, points=5):
    return [(cx + (outer if i % 2 == 0 else inner) * math.cos(i * math.pi / points - math.pi / 2),
             cy + (outer if i % 2 == 0 else inner) * math.sin(i * math.pi / points - math.pi / 2)) for i in range(points * 2)]


def render_recipe(recipe: str, width: int, height: int, *, palette: list[str] | None = None,
                  pixel_art: bool = False, transparent: bool = True, seed: int = 0) -> bytes:
    """Render one of a deliberately finite set of original game-item drawings."""
    if recipe not in RECIPES:
        raise ProviderError("Unknown procedural recipe. Choose: " + ", ".join(RECIPES) + ".")
    colors = list(palette or DEFAULT_PALETTE)
    if not 1 <= len(colors) <= 32:
        raise ProviderError("Procedural palette must contain 1 to 32 colors.")
    for color in colors:
        if not isinstance(color, str) or len(color) not in {4, 7} or not color.startswith("#"):
            raise ProviderError("Procedural palette colors must be hex RGB strings.")
        try:
            ImageColor.getrgb(color)
        except ValueError as exc:
            raise ProviderError("Procedural palette contains an invalid color.") from exc
    colors += list(DEFAULT_PALETTE[len(colors):])
    main, gold, light, ink = colors[:4]
    size = 256 if not pixel_art else min(width, height, 96)
    factor = size / 256
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)

    def xy(points):
        return [(round(x * factor), round(y * factor)) for x, y in points]

    def box(coords):
        return tuple(round(v * factor) for v in coords)

    def line(points, fill=ink, stroke=7):
        d.line(xy(points), fill=fill, width=max(1, round(stroke * factor)), joint="curve")

    def polygon(points, fill, stroke=7):
        d.polygon(xy(points), fill=fill)
        if stroke:
            line([*points, points[0]], ink, stroke)

    def ellipse(coords, fill, outline=None, stroke=6):
        d.ellipse(box(coords), fill=fill, outline=outline, width=max(1, round(stroke * factor)))

    def rounded(coords, radius, fill, outline=ink, stroke=6):
        d.rounded_rectangle(box(coords), round(radius * factor), fill=fill, outline=outline,
                            width=max(1, round(stroke * factor)))

    if recipe == "potion":
        polygon([(104, 51), (152, 51), (152, 92), (187, 132), (190, 181), (170, 205),
                 (86, 205), (66, 181), (69, 132), (104, 92)], _shade(main, 0.8))
        polygon([(78, 139), (128, 147), (178, 135), (180, 175), (164, 193), (92, 193), (76, 175)], main, 0)
        ellipse((79, 125, 177, 151), _shade(main, 1.22), None)
        rounded((95, 35, 161, 69), 7, gold)
        line([(110, 42), (110, 59)], _shade(gold, 1.2), 5)
        line([(88, 157), (88, 174), (96, 182)], light, 6)
        ellipse((132, 162, 144, 174), _shade(main, 1.35))
        ellipse((150, 149, 157, 156), light)
        rounded((113, 99, 143, 128), 5, light, ink, 4)
        line([(123, 109), (133, 119)], gold, 4)
    elif recipe == "gem":
        polygon([(84, 54), (172, 54), (207, 105), (128, 211), (49, 105)], main)
        polygon([(84, 54), (128, 101), (49, 105)], _shade(main, 1.25), 0)
        polygon([(172, 54), (128, 101), (207, 105)], _shade(main, 0.73), 0)
        polygon([(49, 105), (128, 101), (128, 211)], _shade(main, 0.88), 0)
        polygon([(128, 101), (207, 105), (128, 211)], _shade(main, 0.65), 0)
        polygon([(84, 54), (172, 54), (128, 101)], _shade(main, 1.42), 0)
        line([(84, 54), (128, 101), (172, 54)], light, 4)
        line([(49, 105), (128, 101), (207, 105)], ink, 5)
        line([(128, 101), (128, 211)], ink, 5)
        polygon([(84, 54), (172, 54), (207, 105), (128, 211), (49, 105)], None, 7)
    elif recipe == "coin":
        ellipse((47, 53, 209, 219), _shade(gold, 0.63), ink)
        ellipse((47, 40, 209, 204), gold, ink)
        ellipse((65, 58, 191, 186), _shade(gold, 0.83), ink, 4)
        ellipse((72, 63, 185, 175), gold)
        polygon(_star(128, 122, 45, 23), light, 4)
        line([(80, 76), (96, 63), (114, 60)], light, 5)
        for x in (78, 102, 128, 154, 178):
            line([(x, 203), (x, 211)], _shade(gold, 0.85), 3)
    elif recipe == "shield":
        polygon([(48, 63), (128, 36), (208, 63), (198, 144), (173, 182), (128, 215),
                 (83, 182), (58, 144)], gold)
        polygon([(64, 76), (128, 54), (192, 76), (184, 139), (162, 170), (128, 195),
                 (94, 170), (72, 139)], main, 4)
        polygon([(128, 54), (192, 76), (184, 139), (162, 170), (128, 195)], _shade(main, 0.7), 0)
        polygon(_star(128, 121, 42, 20), light, 4)
        ellipse((72, 83, 80, 91), light)
        ellipse((176, 83, 184, 91), light)
    elif recipe == "star":
        polygon(_star(128, 137, 87, 44), _shade(gold, 0.63), 7)
        polygon(_star(128, 123, 87, 44), gold, 7)
        polygon([(128, 36), (128, 121), (78, 98)], _shade(gold, 1.2), 0)
        polygon([(128, 121), (179, 98), (182, 193)], _shade(gold, 0.84), 0)
        line([(119, 78), (111, 99), (90, 105)], light, 6)
        ellipse((112, 124, 119, 136), ink)
        ellipse((139, 124, 146, 136), ink)
    elif recipe == "lantern":
        d.arc(box((98, 20, 158, 89)), 180, 359, fill=ink, width=max(2, round(9 * factor)))
        rounded((78, 83, 178, 192), 8, gold)
        rounded((92, 96, 164, 182), 7, _shade(gold, 1.25), ink, 4)
        polygon([(128, 113), (148, 149), (138, 167), (118, 167), (109, 150)], light, 0)
        polygon([(74, 85), (92, 58), (164, 58), (182, 85)], main)
        rounded((69, 187, 187, 207), 7, main)
        line([(90, 88), (90, 186)], ink, 6)
        line([(166, 88), (166, 186)], ink, 6)
        line([(82, 75), (169, 75)], _shade(main, 1.2), 4)
    elif recipe == "envelope":
        rounded((42, 71, 214, 191), 12, light)
        polygon([(47, 183), (128, 115), (209, 183)], _shade(gold, 1.18), 4)
        polygon([(46, 76), (128, 140), (210, 76)], _shade(light, 0.95), 5)
        ellipse((107, 119, 149, 161), main, ink, 4)
        polygon(_star(128, 139, 11, 5), light, 0)
    elif recipe == "leaf":
        polygon([(56, 188), (58, 124), (88, 79), (141, 53), (204, 43), (198, 109),
                 (169, 159), (126, 186)], main)
        polygon([(56, 188), (204, 43), (198, 109), (169, 159), (126, 186)], _shade(main, 0.76), 0)
        line([(44, 210), (183, 68)], ink, 7)
        line([(78, 175), (83, 122)], light, 4)
        line([(109, 144), (114, 96)], light, 4)
        line([(107, 146), (156, 144)], ink, 4)
        line([(137, 116), (175, 112)], ink, 4)
    elif recipe == "mushroom":
        polygon([(111, 111), (151, 111), (162, 202), (91, 202)], light)
        polygon([(136, 119), (151, 111), (162, 202), (137, 202)], _shade(light, 0.82), 0)
        ellipse((44, 60, 213, 151), _shade(gold, 0.76), ink)
        d.pieslice(box((43, 40, 213, 189)), 180, 360, fill=main, outline=ink, width=max(1, round(7 * factor)))
        ellipse((77, 73, 104, 94), light)
        ellipse((129, 56, 154, 78), light)
        ellipse((164, 88, 190, 109), light)
        line([(105, 190), (107, 161)], _shade(light, 1.12), 5)
    elif recipe == "chest":
        rounded((45, 103, 211, 205), 10, _shade(main, 0.72))
        rounded((45, 61, 211, 137), 20, main)
        rounded((62, 69, 80, 196), 5, gold, ink, 4)
        rounded((176, 69, 194, 196), 5, gold, ink, 4)
        line([(49, 138), (207, 138)], ink, 7)
        rounded((110, 122, 146, 161), 5, gold, ink, 4)
        ellipse((123, 133, 133, 143), ink)
        line([(128, 140), (128, 151)], ink, 4)
        line([(86, 82), (163, 82)], _shade(main, 1.2), 5)
    elif recipe == "key":
        polygon([(113, 104), (141, 104), (141, 180), (174, 180), (174, 202),
                 (137, 202), (137, 218), (112, 218)], gold)
        ellipse((75, 31, 179, 135), gold, ink)
        ellipse((99, 55, 155, 111), (0, 0, 0, 0), ink, 5)
        line([(121, 142), (121, 197)], light, 5)

    # Small four-point glint, seeded only in its location. No global RNG state.
    gx, gy = (207, 47) if seed % 2 == 0 else (48, 49)
    polygon([(gx, gy - 9), (gx + 3, gy - 3), (gx + 9, gy), (gx + 3, gy + 3),
             (gx, gy + 9), (gx - 3, gy + 3), (gx - 9, gy), (gx - 3, gy - 3)], light, 0)
    native_size = min(width, height)
    resampling = Image.Resampling.NEAREST if pixel_art else Image.Resampling.LANCZOS
    image = image.resize((native_size, native_size), resampling)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0) if transparent else _shade(ink, 0.8))
    canvas.alpha_composite(image, ((width - native_size) // 2, (height - native_size) // 2))
    out = io.BytesIO()
    canvas.save(out, format="PNG", compress_level=9)
    return out.getvalue()


class ProceduralProvider:
    def generate(self, request: GenerationRequest) -> GenerationResult:
        try:
            validate_request(request)
            if request.references:
                raise ProviderError("Procedural recipes cannot condition on reference images. Use a reference-capable provider or a new unreferenced recipe asset.")
            recipe = request.options.get("recipe", "potion")
            data = render_recipe(recipe, request.width, request.height,
                                 palette=request.options.get("palette"),
                                 pixel_art=bool(request.options.get("pixel_art", False)),
                                 transparent=bool(request.options.get("transparent", True)),
                                 seed=request.seed or 0)
            path, info = save_output(request, data)
            return GenerationResult("succeeded", output_path=path, actual_cost=0.0, metadata={
                "provider": "procedural", "model": "original-recipes-v1", "recipe": recipe,
                "seed": request.seed or 0, "deterministic": True, "model_called": False,
                "prompt_interpretation": "Finite recipe rendering; prose instructions are recorded but not interpreted by an AI model.",
                **info,
            })
        except (ProviderError, OSError, TypeError, ValueError) as exc:
            return GenerationResult("failed", actual_cost=0.0, error=str(exc) if isinstance(exc, ProviderError) else "Could not render the procedural recipe.")

    def poll(self, job_id: str, request: GenerationRequest) -> GenerationResult:
        return GenerationResult("failed", error="Procedural rendering is synchronous and has no remote job to poll.")
