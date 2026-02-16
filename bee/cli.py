from __future__ import annotations
import argparse
import json
import sys
import traceback
from pathlib import Path

from .recorder.selenium_recorder import record
from .generator.project_scaffold import scaffold, ensure_project_dirs
from .generator.gherkin import steps_to_gherkin, write_feature
from .reporter.genreport import GenReport

def cmd_create(args):
    project_dir = Path(args.path).resolve()
    scaffold(project_dir, name=args.name, platform=args.platform, engine=args.engine)
    print(f"Created project at: {project_dir}")

def cmd_record(args):
    out = Path(args.out).resolve()
    try:
        record(args.url, out, headless=args.headless, seconds=args.seconds, browser=args.browser)
        print(f"Recording saved to: {out}")
    except Exception:
        # Try to write a log inside the project outputs/logs
        proj = out.parent.parent if out.parent.name == "recordings" else out.parent
        log_dir = proj / "outputs" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        ts = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
        log_file = log_dir / f"record_error_{ts}.txt"
        tb = traceback.format_exc()
        log_file.write_text(tb, encoding="utf-8", errors="ignore")

        print("ERROR: Recording failed.", file=sys.stderr)
        print(f"Log written to: {log_file}", file=sys.stderr)
        print(tb, file=sys.stderr)
        raise SystemExit(1)

def cmd_generate(args):
    recording = Path(args.recording).resolve()
    steps = json.loads(recording.read_text(encoding="utf-8"))

    selectors = {}
    for s in steps:
        if s.get("action") in ("click","fill","select"):
            selectors[s.get("name","element")] = {
                "primary": s.get("primary"),
                "fallbacks": s.get("fallbacks", [])
            }

    out_dir = Path(args.out_dir).resolve() if args.out_dir else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "bee_selectors.json").write_text(
        json.dumps(selectors, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    feature_text = steps_to_gherkin(steps, feature_name=args.feature_name)
    out_feature = (out_dir / args.feature) if not Path(args.feature).is_absolute() else Path(args.feature)
    out_feature.parent.mkdir(parents=True, exist_ok=True)
    write_feature(out_feature, feature_text)

    print(f"Wrote feature: {out_feature}")
    print(f"Wrote selector map: {out_dir / 'bee_selectors.json'}")

def cmd_report(args):
    project_dir = Path(args.project).resolve()
    ensure_project_dirs(project_dir)
    rep = GenReport(project_dir)
    out = rep.generate(title=args.title or "BEE Test Report")
    print(json.dumps(out, indent=2, ensure_ascii=False))

def build_parser():
    p = argparse.ArgumentParser(prog="bee", description="BEE MVP: record -> generate BDD -> run")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create", help="Create a project structure")
    c.add_argument("--path", required=True, help="Path to project directory")
    c.add_argument("--name", required=True, help="Project name")
    c.add_argument("--platform", default="web", choices=["web","mobile","desktop"])
    c.add_argument("--engine", default="selenium", choices=["selenium","playwright"])
    c.set_defaults(func=cmd_create)

    r = sub.add_parser("record", help="Record web interactions in the browser")
    r.add_argument("--url", required=True)
    r.add_argument("--out", required=True, help="Output JSON file")
    r.add_argument("--browser", default="chrome", choices=["chrome","edge","firefox"])
    r.add_argument("--headless", action="store_true")
    r.add_argument("--seconds", type=int, default=None)
    r.set_defaults(func=cmd_record)

    g = sub.add_parser("generate", help="Generate feature + selector map from a recording JSON")
    g.add_argument("--recording", required=True)
    g.add_argument("--feature", default="features/recorded.feature", help="Feature path (relative to out_dir unless absolute)")
    g.add_argument("--feature-name", dest="feature_name", default="Recorded Feature")
    g.add_argument("--out-dir", dest="out_dir", default=None, help="Directory where bee_selectors.json and feature will be written. Default: CWD")
    g.set_defaults(func=cmd_generate)

    rep = sub.add_parser("report", help="Generate HTML/PDF report from outputs/evidences")
    rep.add_argument("--project", required=True, help="Project directory")
    rep.add_argument("--title", default=None)
    rep.set_defaults(func=cmd_report)

    return p

def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)

if __name__ == "__main__":
    main()
