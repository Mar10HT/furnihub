"""Generate a synthetic vendor CSV: python scripts/generate_vendor_csv.py data/vendor.csv --rows 50000"""
import argparse
import csv
import os
import random

CATEGORIES = {
    "sofas": ["Sofa", "Sillon", "Loveseat"],
    "mesas": ["Mesa de comedor", "Mesa de centro", "Escritorio"],
    "sillas": ["Silla", "Banqueta", "Taburete"],
    "camas": ["Cama", "Cabecero", "Litera"],
    "almacenaje": ["Estante", "Comoda", "Aparador"],
}
STYLES = ["Oslo", "Nordic", "Roble", "Milan", "Rustico", "Loft", "Zen", "Atlas", "Bruma", "Lima"]
COLORS = ["negro", "blanco", "roble", "nogal", "gris", "azul", "verde"]
SIZES = ["80x40 cm", "120x60 cm", "160x90 cm", "180x90 cm", "200x100 cm"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--rows", type=int, default=50_000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    rnd = random.Random(args.seed)

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["sku", "name", "description", "category", "status",
                    "variant_sku", "color", "size", "price", "stock"])
        written, n = 0, 0
        while written < args.rows:
            n += 1
            cat = rnd.choice(list(CATEGORIES))
            kind = rnd.choice(CATEGORIES[cat])
            name = f"{kind} {rnd.choice(STYLES)} {n}"
            sku = f"MUE-{n:06d}"
            base = rnd.randint(40, 1800)
            for v in range(rnd.randint(1, 5)):
                if written >= args.rows:
                    break
                w.writerow([
                    sku, name, f"{name}: mueble de madera y acabado duradero.", cat, "active",
                    f"{sku}-{v + 1}", rnd.choice(COLORS), rnd.choice(SIZES),
                    f"{base + v * rnd.randint(5, 60)}.{rnd.choice(['00', '50', '99'])}",
                    rnd.randint(0, 80),
                ])
                written += 1
    print(f"wrote {written} rows ({n} products) to {args.out}")


if __name__ == "__main__":
    main()
