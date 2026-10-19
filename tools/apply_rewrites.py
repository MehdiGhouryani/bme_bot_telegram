# apply_rewrites.py SRC_DB DEST_DB rw_dir  — بازنویسی‌ها را روی یک *کپی* اعمال و اعتبارسنجی می‌کند.
import importlib.util, pathlib, shutil, sqlite3, sys
import check_equipment_db as chk
src, dest, rwdir = sys.argv[1:4]
shutil.copy(src, dest)
conn = sqlite3.connect(dest)
bad = 0
for f in sorted(pathlib.Path(rwdir).glob("*.py")):
    spec = importlib.util.spec_from_file_location(f.stem, f); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    for col, text in m.REWRITE.items():
        text = text.strip()
        probs = chk.definition_legacy_problems(text) if col == "definition" else chk.rich_problems(text)
        if col == "definition" and chk._utf16_len(text) > 1024: probs.append(f"طول {chk._utf16_len(text)}>1024")
        if probs: bad += 1; print("❌", f.stem, col, probs)
        old = conn.execute(f"SELECT {col} FROM information WHERE name=?", (f.stem,)).fetchone()
        assert old, f"{f.stem} not in DB"
        conn.execute(f"UPDATE information SET {col}=? WHERE name=?", (text, f.stem))
        print(f"✓ {f.stem}/{col}: {len(old[0])} → {len(text)} کاراکتر ({100*len(text)//len(old[0])}%)")
conn.commit(); conn.close()
print("مشکل:", bad)
