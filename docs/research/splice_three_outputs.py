from pathlib import Path

append = Path(r"D:\PersonProjects\DramaClip\docs\research\append-three-libraries.xml")
tail = Path(r"D:\PersonProjects\DramaClip\docs\research\three-outputs-revised.xml")

text = append.read_text(encoding="utf-8")
marker = "<h2>八、三版对比：同一部剧怎么测</h2>"
if marker not in text:
    raise SystemExit(f"marker not found: {marker}")
prefix = text.split(marker, 1)[0]
append.write_text(prefix + tail.read_text(encoding="utf-8"), encoding="utf-8")
print("updated", append)
