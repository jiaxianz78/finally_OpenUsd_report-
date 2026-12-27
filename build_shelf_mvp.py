"""planogram.csv -> USD 貨架。只用 Python 標準函式庫。
  python build_shelf_mvp.py            建置一次
  python build_shelf_mvp.py --watch    CSV 存檔後自動重建
  python build_shelf_mvp.py --assets   覆蓋重建 assets/
"""
import csv, math, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS, OUT, CSV = ROOT.parent / "assets", ROOT / "out", ROOT / "planogram.csv"
WIDTH, DEPTH, PITCH, BOARD, BASE_Y, SLOTS = 1.2, 0.45, 0.36, 0.02, 0.10, 3
SLOT_W = WIDTH / SLOTS
NOMINAL = {"Bottle": (0.08, 0.30), "Cup": (0.08, 0.10)}          # 直徑, 高
VARIANTS = {"Bottle": {"amber": (0.45, 0.22, 0.05), "green": (0.05, 0.35, 0.15)},
            "Cup": {"white": (0.85, 0.85, 0.82), "blue": (0.10, 0.25, 0.70)}}
STATUS = {"ok": None, "low": (1.0, 0.65, 0.0), "out": (0.9, 0.02, 0.02)}


def write(path, default_prim, body, extra=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    head = (f'#usda 1.0\n(\n    defaultPrim = "{default_prim}"\n'
            f'    metersPerUnit = 1.0\n    upAxis = "Y"\n{extra})\n\n')
    path.write_text(head + body, encoding="utf-8")


def mesh(name, points, faces, uvs):
    """faces: 每面的點索引(逆時針)；uvs: 對應的 faceVarying UV。"""
    fmt = lambda seq: ", ".join("(" + ", ".join(f"{v:.5f}" for v in p) + ")" for p in seq)
    return f'''def Mesh "{name}" (prepend apiSchemas = ["MaterialBindingAPI"])
{{
    uniform token subdivisionScheme = "none"
    int[] faceVertexCounts = [{", ".join(str(len(f)) for f in faces)}]
    int[] faceVertexIndices = [{", ".join(str(i) for f in faces for i in f)}]
    point3f[] points = [{fmt(points)}]
    texCoord2f[] primvars:st = [{fmt(uv for f in uvs for uv in f)}] (interpolation = "faceVarying")
}}
'''


def box(name, cx, cy, cz, sx, sy, sz):
    p = [(cx + dx * sx / 2, cy + dy * sy / 2, cz + dz * sz / 2)
         for dz in (-1, 1) for dy in (-1, 1) for dx in (-1, 1)]
    f = [(4, 5, 7, 6), (1, 0, 2, 3), (5, 1, 3, 7), (0, 4, 6, 2), (6, 7, 3, 2), (0, 1, 5, 4)]
    return mesh(name, p, f, [[(0, 0), (1, 0), (1, 1), (0, 1)]] * 6)


def lathe(name, profile, n=24):
    """profile: [(半徑, 高度)] 由下往上，繞 Y 軸旋轉成網格。"""
    pts = [(r * math.cos(2 * math.pi * i / n), y, -r * math.sin(2 * math.pi * i / n))
           for r, y in profile for i in range(n)]
    faces, uvs, last = [], [], len(profile) - 1
    for k in range(last):
        for i in range(n):
            j = (i + 1) % n
            faces.append((k * n + i, k * n + j, (k + 1) * n + j, (k + 1) * n + i))
            uvs.append([(i / n, k / last), ((i + 1) / n, k / last),
                        ((i + 1) / n, (k + 1) / last), (i / n, (k + 1) / last)])
    for ring, order in ((0, range(n - 1, -1, -1)), (last, range(n))):   # 底蓋、頂蓋
        faces.append(tuple(ring * n + i for i in order))
        uvs.append([(0.5 + 0.5 * math.cos(2 * math.pi * i / n),
                     0.5 + 0.5 * math.sin(2 * math.pi * i / n)) for i in order])
    return mesh(name, pts, faces, uvs)


def material(name, path, color):
    return f'''def Material "{name}"
{{
    token outputs:surface.connect = <{path}/{name}/Shader.outputs:surface>
    def Shader "Shader"
    {{
        uniform token info:id = "UsdPreviewSurface"
        color3f inputs:diffuseColor = {color}
        float inputs:roughness = 0.5
        token outputs:surface
    }}
}}
'''


def build_asset(name, meshes, color, variants=None, force=False):
    """X.usd(入口) -> X_payload.usd(材質) -> X.geom.usd(幾何)"""
    d = ASSETS / name
    entry = d / f"{name}.usd"
    if entry.exists() and not force:
        return
    write(d / f"{name}.geom.usd", name,
          f'def Xform "{name}"\n{{\ndef Scope "geom"\n{{\n' + "".join(meshes.values()) + "}\n}\n")
    binds = "".join(f'over "{m}"\n{{\nrel material:binding = </{name}/mtl/Body>\n}}\n' for m in meshes)
    write(d / f"{name}_payload.usd", name,
          f'def Xform "{name}" (prepend references = @./{name}.geom.usd@)\n{{\n'
          f'def Scope "mtl"\n{{\n{material("Body", f"/{name}/mtl", color)}}}\n'
          f'over "geom"\n{{\n{binds}}}\n}}\n')
    meta = f'    kind = "component"\n    prepend payload = @./{name}_payload.usd@\n'
    sets = ""
    if variants:
        first = next(iter(variants))
        meta += f'    variants = {{ string packaging = "{first}" }}\n    prepend variantSets = "packaging"\n'
        sets = 'variantSet "packaging" = {\n' + "".join(
            f'"{v}" {{\nover "mtl" {{ over "Body" {{ over "Shader" {{\n'
            f'color3f inputs:diffuseColor = {c}\n}}\n}}\n}}\n}}\n' for v, c in variants.items()) + "}\n"
    write(entry, name, f'def Xform "{name}" (\n{meta})\n{{\n{sets}}}\n')


def build_assets(force):
    height = BASE_Y + 3 * PITCH + 0.34
    boards = {f"Tier{i+1}": box(f"Tier{i+1}", 0, BASE_Y + i * PITCH - BOARD / 2, 0, WIDTH, BOARD, DEPTH)
              for i in range(4)}
    for side, x in (("Left", -WIDTH / 2 - 0.01), ("Right", WIDTH / 2 + 0.01)):
        boards[side] = box(side, x, height / 2, 0, 0.02, height, DEPTH)
    boards["Back"] = box("Back", 0, height / 2, -DEPTH / 2 - 0.005, WIDTH, height, 0.01)
    build_asset("Shelf", boards, (0.35, 0.25, 0.18), force=force)
    bottle = lathe("Body", [(0.036, 0), (0.04, 0.01), (0.04, 0.19), (0.015, 0.24), (0.015, 0.30)])
    cup = lathe("Body", [(0.030, 0), (0.040, 0.10)])
    for name, m in (("Bottle", bottle), ("Cup", cup)):
        build_asset(name, {"Body": m}, next(iter(VARIANTS[name].values())), VARIANTS[name], force)


def read_rows():
    rows, seen = [], set()
    with CSV.open(encoding="utf-8-sig", newline="") as f:
        for line, r in enumerate(csv.DictReader(f), start=2):
            try:
                r = {k: v.strip() for k, v in r.items()}
                tier, slot, n = int(r["shelf_tier"]), int(r["slot_idx"]), int(r["facings"])
                asset, pack, status = r["asset"], r["packaging"], r["stock_status"].lower()
                dia, h = (float(v) for v in r["size_m"].lower().split("x"))
                assert 1 <= tier <= 4 and 0 <= slot < SLOTS, "層號或貨道超出範圍"
                assert pack in VARIANTS[asset], f"{asset} 沒有包裝 {pack}"
                assert status in STATUS, "stock_status 只能是 ok / low / out"
                assert n > 0 and dia > 0 and n * dia <= SLOT_W + 1e-9, "排面放不下這個貨道"
                assert 0 < h <= PITCH - BOARD, "商品太高"
                assert (tier, slot) not in seen, "層號與貨道重複"
            except (AssertionError, KeyError, ValueError, AttributeError) as e:
                raise ValueError(f"CSV 第 {line} 行錯誤：{e}")
            seen.add((tier, slot))
            rows.append((tier, slot, asset, pack, n, dia, h, status))
    return rows


def build(force=False):
    rows = read_rows()           # 全部檢查通過才寫檔
    build_assets(force)
    write(OUT / "01_shelf_base.usda", "Store",
          'def Xform "Store"\n{\ndef Xform "Shelf" (prepend references = @../../assets/Shelf/Shelf.usd@)\n{\n}\n}\n')
    write(OUT / "02_liquor_catalog.usda", "Store", "".join(
        f'class Xform "_class_{a}" (prepend references = @../../assets/{a}/{a}.usd@)\n{{\n}}\n'
        for a in NOMINAL))

    placed, overlay = "", ""
    for tier, slot, asset, pack, n, dia, h, status in rows:
        sname = f"T{tier}_S{slot}"
        left = -WIDTH / 2 + slot * SLOT_W
        y = BASE_Y + (tier - 1) * PITCH
        sx, sy = dia / NOMINAL[asset][0], h / NOMINAL[asset][1]
        placed += f'def Xform "{sname}"\n{{\n'
        for i in range(n):
            x = left + SLOT_W * (i + 0.5) / n
            placed += f'''def Xform "F{i:02d}" (
    prepend inherits = </_class_{asset}>
    variants = {{ string packaging = "{pack}" }}
)
{{
    double3 xformOp:translate = ({x:.4f}, {y:.4f}, 0.1)
    float3 xformOp:scale = ({sx:.4f}, {sy:.4f}, {sx:.4f})
    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
}}
'''
        placed += "}\n"
        if STATUS[status]:
            overlay += f'''over "{sname}" (prepend apiSchemas = ["MaterialBindingAPI"])
{{
    rel material:binding = </Store/StatusMaterials/{status}> (bindMaterialAs = "strongerThanDescendants")
}}
'''
    write(OUT / "03_planogram_placed.usda", "Store",
          f'over "Store"\n{{\ndef Xform "Products"\n{{\n{placed}}}\n}}\n')
    mats = "".join(material(s, "/Store/StatusMaterials", c) for s, c in STATUS.items() if c)
    write(OUT / "04_stock_overlay.usda", "Store",
          f'over "Store"\n{{\ndef Scope "StatusMaterials"\n{{\n{mats}}}\nover "Products"\n{{\n{overlay}}}\n}}\n')
    subs = "".join(f"        @./{f}.usda@,\n" for f in
                   ("04_stock_overlay", "03_planogram_placed", "02_liquor_catalog", "01_shelf_base"))
    write(OUT / "shelf_mvp.usda", "Store", "", f"    subLayers = [\n{subs}    ]\n")
    print(f"完成：{len(rows)} 個貨道 -> {OUT / 'shelf_mvp.usda'}")


def main():
    force, watch, last = "--assets" in sys.argv, "--watch" in sys.argv, None
    if not watch:
        return build(force)
    print("監看 planogram.csv 中，Ctrl+C 結束")
    while True:
        try:
            stamp = CSV.stat().st_mtime_ns
            if stamp != last:
                build(force)
                last, force = stamp, False
                print("請到 usdview 按 File > Reload All Layers")
        except (OSError, ValueError) as e:
            print(e)
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as e:
        sys.exit(str(e))

