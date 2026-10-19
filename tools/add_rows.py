# add_rows.py SRC DEST rw_new — سطر جدید (فقط اگر نام وجود ندارد) درج و اعتبارسنجی می‌کند.
import importlib.util, pathlib, shutil, sqlite3, sys
import check_equipment_db as chk
src, dest, d = sys.argv[1:4]
shutil.copy(src, dest); c = sqlite3.connect(dest); bad = 0
for f in sorted(pathlib.Path(d).glob("*.py")):
    spec = importlib.util.spec_from_file_location(f.stem, f); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    assert not c.execute("select 1 from information where name=?", (f.stem,)).fetchone(), f.stem+" exists"
    row = {}
    for col, t in m.REWRITE.items():
        t = t.strip()
        p = chk.definition_legacy_problems(t) if col == "definition" else chk.rich_problems(t)
        if col == "definition" and chk._utf16_len(t) > 1024: p.append("len>1024")
        if p: bad += 1; print("❌", f.stem, col, p)
        row[col] = t
    cols = ["name"] + list(row)
    c.execute(f"insert into information ({','.join(cols)}) values ({','.join('?'*len(cols))})", [f.stem] + list(row.values()))
    print("✓", f.stem)
c.commit(); print("مشکل:", bad, "| ردیف‌ها:", c.execute("select count(*) from information").fetchone()[0])
