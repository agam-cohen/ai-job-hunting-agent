"""Offline end-to-end test: fixture career APIs -> scoring -> tailored CVs -> digest (no network, no email)."""
import shutil, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jobagent.config import load_config
from jobagent.http import FixtureFetcher
from jobagent.pipeline import run
from jobagent.cv import TruthGuard

def make_root():
    tmp = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "config", tmp / "config")
    shutil.copytree(ROOT / "templates", tmp / "templates")
    cfg_text = (tmp / "config/companies.yaml").read_text(encoding="utf-8")
    return tmp

def test_pipeline():
    root = make_root()
    cfg = load_config(root)
    cfg.companies = [c for c in cfg.companies if c["name"] in ("NVIDIA", "Forter")]
    fx = ROOT / "tests/fixtures"
    f = FixtureFetcher({"/NVIDIAExternalCareerSite/jobs": "workday_list.json",
                        "/NVIDIAExternalCareerSite/job/": "workday_detail.json",
                        "boards/forter": "greenhouse.json"}, base=fx)
    s1 = run(cfg, fetcher=f, notify=False, llm=None)
    print(s1)
    assert s1["listed"] == 6 and s1["new"] == 6
    assert s1["prepared"] >= 1, "student AI role should be prepared"
    files = sorted(p.name for p in (root / "output/resumes").iterdir())
    print(files)
    assert any(n.endswith(".pdf") for n in files) and any(n.endswith(".docx") for n in files)
    s2 = run(cfg, fetcher=f, notify=False, llm=None)
    assert s2["new"] == 0, "second run must not re-notify seen jobs"
    from jobagent.db import DB
    db = DB(cfg.db_path)
    rows = {r["title"]: r for r in db.conn.execute("SELECT * FROM jobs")}
    for t, r in rows.items():
        print(f"{r['status']:<10} {str(r['score']):>4}  {t}")
    assert rows["Data Engineer"]["status"] in ("Low match",), "3+ years role must not be prepared"
    assert rows["Senior Chip Design Engineer"]["status"] == "Archived"
    assert rows["Software Engineer, Networking"]["status"] == "Archived"  # US location
    return root

def test_guard():
    cv = ROOT / "config/master_cv.md"
    cv = cv if cv.exists() else ROOT / "config/master_cv.example.md"
    g = TruthGuard(cv.read_text(encoding="utf-8"), ["kubernetes", "aws", "terraform"])
    assert g.check("Achieved 0.40 MAP@10 with PySpark")[0]
    assert not g.check("Cut latency by 40% using PySpark")[0]
    assert not g.check("Deployed on Kubernetes")[0]
    assert not g.check("Provisioned infra with Terraform")[0]

if __name__ == "__main__":
    test_guard()
    r = test_pipeline()
    print("ALL OK", r)
