"""Integration with Agent 4's persisted report set and browser evidence."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
from http.server import ThreadingHTTPServer

from playwright.sync_api import sync_playwright, expect
import server
from evaluation_view import InvalidEvaluation, load_evaluation

HERE = Path(__file__).resolve().parent


@contextlib.contextmanager
def viewer(data):
    httpd=ThreadingHTTPServer(("127.0.0.1",0),server.make_handler("fixture",None,data))
    thread=threading.Thread(target=httpd.serve_forever,daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def invalid(path):
    try:
        load_evaluation(path)
    except InvalidEvaluation:
        return
    raise AssertionError("Invalid reports were accepted")


def rewrite(path, fn):
    original=path.read_bytes()
    obj=json.loads(original)
    fn(obj)
    path.write_text(json.dumps(obj))
    return original


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation-dir",type=Path,required=True)
    parser.add_argument("--evidence-revision",required=True)
    args=parser.parse_args()
    root=args.evaluation_dir.resolve()
    data=load_evaluation(root)
    print("Agent 4 evidence revision:",args.evidence_revision,flush=True)
    print("Executed source revision:",data["commit_sha"],flush=True)
    baseline=next(s for s in data["scenarios"] if s["scenario"]=="drukke-dag")
    assert baseline["modes"]["naive"]["metrics"] is not None
    assert baseline["modes"]["coordinated"]["metrics"] is not None
    for s in data["scenarios"]:
        for mode, row in s["modes"].items():
            print("OBS",s["scenario"],mode,row["status"],
                  row["metrics"]["on_time_share"] if row["metrics"] else None,flush=True)
    assert len(data["scenarios"])>=3
    assert "report" not in data and "attempts" not in json.dumps(data)
    print("PASS selected aggregate-only evaluation summary, independent from snapshot",flush=True)

    with tempfile.TemporaryDirectory(prefix="onegov-dashboard-eval-negative-") as tmp:
        target=Path(tmp)/"reports"
        shutil.copytree(root,target)
        report=target/"drukke-dag/naive/report.json"
        old=rewrite(report,lambda r:r["metrics"].update(on_time_share=0.99))
        invalid(target)
        report.write_bytes(old)
        print("PASS changed report refused by artifact digest",flush=True)
        manifest=target/"drukke-dag/coordinated/run.json"
        old=rewrite(manifest,lambda r:r["input_hashes"].update({"data/policy.yaml":"0"*64}))
        invalid(target)
        manifest.write_bytes(old)
        print("PASS nonmatching input policy hash refused",flush=True)
        old=rewrite(manifest,lambda r:r.update(reference_work_rule="different"))
        invalid(target)
        manifest.write_bytes(old)
        print("PASS different reference-work rule refused",flush=True)
        index=target/"comparison.json"
        old=rewrite(index,lambda r:r["results"][0].update(report="../../private.json"))
        invalid(target)
        index.write_bytes(old)
        print("PASS report path substitution refused",flush=True)
        old=rewrite(index,lambda r:r["results"].append(r["results"][0]))
        invalid(target)
        index.write_bytes(old)
        print("PASS duplicate scenario/mode refused",flush=True)
        old=rewrite(index,lambda r:r["results"][0].update(on_time_share=0.12))
        invalid(target)
        index.write_bytes(old)
        print("PASS index score inconsistent with report refused",flush=True)
        old=rewrite(index,lambda r:r.update(results=[x for x in r["results"] if x["scenario"]=="drukke-dag" and x["mode"]=="naive"]))
        one=load_evaluation(target)
        assert one["scenarios"][0]["modes"]["naive"]["status"]=="not comparable"
        assert one["scenarios"][0]["modes"]["naive"]["metrics"] is None
        index.write_bytes(old)
        print("PASS one run cannot produce a mode comparison",flush=True)
        if baseline["modes"]["fair-share"]["status"]=="not available":
            def fake_score(i):
                next(r for r in i["results"] if r["scenario"]=="drukke-dag" and r["mode"]=="fair-share")["on_time_share"]=0.95
            old=rewrite(index,fake_score)
            invalid(target)
            index.write_bytes(old)
            print("PASS unavailable fair-share cannot receive a fabricated score",flush=True)
        assert load_evaluation(target)==data
        print("PASS original report set intact after independent negative cases",flush=True)

    with sync_playwright() as pw:
        chrome_path=os.environ.get("CHROME_EXECUTABLE","/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        browser=pw.chromium.launch(headless=True,**({"executable_path":chrome_path} if Path(chrome_path).exists() else {}))
        page=browser.new_page(viewport={"width":1440,"height":1100},device_scale_factor=1)
        errors=[]
        page.on("pageerror",lambda e: errors.append(str(e)))
        with viewer(data) as base:
            page.goto(base + "/capaciteit")
            expect(page.locator("#notice")).to_contain_text("VOORBEELDDATA")
            expect(page.locator("#evaluation-output")).to_contain_text("Opgeslagen simulatie · geen live meting")
            expect(page.locator("#evaluation-output")).to_contain_text(data["commit_sha"])
            expect(page.locator("#comparison-default")).to_be_hidden()
            expect(page.locator("#evaluation-output")).to_contain_text("Aangeboden werk (fictieve ref.-GPU-s)")
            for mode in ("naive", "coordinated", "fair-share"):
                metrics = baseline["modes"][mode]["metrics"]
                if metrics is not None:
                    score = f'{metrics["on_time_share"]:.2%}'.replace(".", ",")
                    expect(page.locator("#evaluation-output")).to_contain_text(score)
            if baseline["modes"]["fair-share"]["metrics"] is None:
                expect(page.locator("#evaluation-output")).to_contain_text("Niet beschikbaar")
            page.locator("#evaluation-scenario").select_option("drukke-dag")
            expect(page.locator(".eval-detail tbody tr")).to_have_count(4)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.locator("#comparison").scroll_into_view_if_needed()
            page.screenshot(path=str(HERE/"evidence/portal/evaluation-baseline-wide.png"),animations="disabled")
            mobile=browser.new_page(viewport={"width":390,"height":844},device_scale_factor=1,is_mobile=True,has_touch=True)
            mobile.goto(base + "/capaciteit")
            expect(mobile.locator("#evaluation-output")).to_contain_text("Opgeslagen simulatie · geen live meting")
            mobile.locator("#comparison").scroll_into_view_if_needed()
            assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            mobile.screenshot(path=str(HERE/"evidence/portal/evaluation-baseline-mobile.png"),animations="disabled")
            print("PASS browser renders separately sourced baseline, scenario selection and responsive table",flush=True)
        with viewer({"source":"saved_simulator_reports","error":"Rapporten onvolledig, gewijzigd of niet vergelijkbaar"}) as base:
            page.goto(base + "/capaciteit")
            expect(page.locator("#evaluation-output")).to_contain_text("Evaluatierapporten geweigerd")
            expect(page.locator("#comparison-default")).to_be_visible()
            expect(page.locator("#evaluation-output")).not_to_contain_text("53,28%")
            assert not page.locator("#evaluation-output table").count()
            print("PASS invalid reports visibly refused with no numeric fallback",flush=True)
        with viewer(None) as base:
            page.goto(base + "/capaciteit")
            expect(page.locator("#evaluation-output")).to_contain_text("Geen afzonderlijke evaluatierapporten")
            expect(page.locator("#comparison-default")).to_be_visible()
        assert not errors,errors
        browser.close()
    print("PASS no uncaught browser errors",flush=True)
    print("ALL EVALUATION VIEW CHECKS PASSED (saved simulator evidence, no live metrics)",flush=True)


if __name__=="__main__":
    main()
