import sqlite3, json
from pathlib import Path

db = Path(r"D:\PersonProjects\DramaClip\data\data.db")
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row

project_id = "b2f640c592e540c7b61fbd1f2bbebb2a"
print("PROJECT", project_id)

for row in conn.execute(
    "select id,narration_mode,angle,angle_reason,status,created_at,batch_id,plan_data from narration_plans where project_id=? order by created_at desc",
    (project_id,),
):
    plan = json.loads(row["plan_data"] or "{}")
    timeline = plan.get("timeline") or []
    total = 0.0
    for seg in timeline:
        try:
            total += max(0.0, float(seg.get("end", 0)) - float(seg.get("start", 0)))
        except Exception:
            pass
    print(row["narration_mode"], "|", row["angle"], "|", round(total, 1), "s |", row["status"], "|", row["batch_id"])
