"""CPython 3.12 build host only. The installed app includes its own interpreter."""

import msilib as m
import uuid
from msilib import schema, sequence
from pathlib import Path

root = Path("build/v2/output/Skyfall").resolve()
assert m.AMD64 and (root / "Skyfall.exe").is_file() and (root / "_internal/skyfall-surface.exe").is_file()
out = Path("dist/Skyfall-2.0.0-x64.msi")
out.parent.mkdir(exist_ok=True)
db = m.init_database(str(out), schema, "Skyfall", m.gen_uuid(), "2.0.0", "Skyfall contributors")
m.add_tables(db, sequence)
upgrade = "{CD3085F8-42CE-46E2-AE2E-95BB9432B8A9}"
m.add_data(
    db,
    "Property",
    [
        ("UpgradeCode", upgrade),
        ("ALLUSERS", "1"),
        ("ARPNOMODIFY", "1"),
        ("SecureCustomProperties", "OLDPRODUCTS"),
    ],
)
m.add_data(db, "Upgrade", [(upgrade, None, "2.0.0", None, 513, None, "OLDPRODUCTS")])
for table in ["InstallExecuteSequence", "InstallUISequence"]:
    existing = {r[0] for r in getattr(sequence, table)}
    if "FindRelatedProducts" not in existing:
        m.add_data(db, table, [("FindRelatedProducts", None, 25)])
    if table == "InstallExecuteSequence" and "RemoveExistingProducts" not in existing:
        m.add_data(db, table, [("RemoveExistingProducts", "OLDPRODUCTS", 1450)])
cab = m.CAB("Skyfall.cab")
feature = m.Feature(db, "Desktop", "Skyfall", "Windows desktop assistant", 1)
base = m.Directory(db, cab, None, str(root), "TARGETDIR", "SourceDir")
programs = m.Directory(db, cab, base, ".", "ProgramFiles64Folder", ".")
menu = m.Directory(db, cab, base, ".", "ProgramMenuFolder", ".")
dirs = {root: m.Directory(db, cab, programs, ".", "INSTALLDIR", "Skyfall")}
for i, path in enumerate(sorted(root.rglob("*"))):
    parent = dirs[path.parent]
    if path.is_dir():
        dirs[path] = m.Directory(
            db, cab, parent, path.name, "D" + str(i), parent.make_short(path.name) + "|" + path.name
        )
    else:
        key = "C" + str(i)
        guid = "{" + str(uuid.uuid5(uuid.UUID(upgrade), path.relative_to(root).as_posix())) + "}"
        parent.start_component(key, feature, 0, path.name, guid)
        parent.add_file(path.name)
        if path == root / "Skyfall.exe":
            m.add_data(
                db,
                "Shortcut",
                [
                    (
                        "Skyfall",
                        "ProgramMenuFolder",
                        "Skyfall",
                        key,
                        "[INSTALLDIR]Skyfall.exe",
                        None,
                        "Skyfall",
                        None,
                        None,
                        None,
                        1,
                        "INSTALLDIR",
                    )
                ],
            )
cab.commit(db)
print(out, out.stat().st_size, "bytes", cab.index, "files")
