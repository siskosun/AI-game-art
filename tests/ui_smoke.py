"""Optional real-browser smoke, isolated workspace, no external calls.

Run: PYTHONPATH=src python tests/ui_smoke.py --browser /path/to/chromium
Requires Playwright Python plus a Chromium binary. It starts its own local server,
creates and reviews real artifacts, exercises publication/export/evaluation, and
removes the workspace. Screenshots, if requested, stay outside the repository.
"""
import argparse
import io
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aiga-browser-") as directory:
        root = Path(directory)
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        env.pop("AIGA_TOKEN", None)
        server = subprocess.Popen([sys.executable, "-m", "gameart", "--data", str(root / "workspace"), "serve", "--port", str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(80):
                try:
                    urllib.request.urlopen(base + "/health", timeout=1).close()
                    break
                except Exception:
                    if server.poll() is not None:
                        raise RuntimeError("Studio process exited during startup")
                    time.sleep(.1)
            else:
                raise RuntimeError("Studio did not start")
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, executable_path=args.browser, args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": 1440, "height": 1050}, device_scale_factor=1)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
                page.set_default_timeout(15000)
                page.goto(base)
                expect(page.get_by_role("button", name="打开本地示例")).to_be_visible()
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "welcome.png"), full_page=True)
                page.get_by_role("button", name="打开本地示例").click()
                expect(page.locator(".asset-card")).to_have_count(6)
                expect(page.locator(".asset-card .art.loaded")).to_have_count(6)
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "assets.png"), full_page=True)

                # Real human-declared review on one demonstration image.
                page.get_by_role("button", name="林间药剂，待评审，打开详情").click()
                expect(page.locator("#dialog-title")).to_have_text("林间药剂")
                page.get_by_role("button", name="查看原始尺寸").click()
                expect(page.locator(".inspector-image")).to_have_class(re.compile(r"\bnative-size\b"))
                page.get_by_role("button", name="适应画布").click()
                review = page.locator(".visual-review")
                review.get_by_label("判断与修改理由").fill("轮廓完整，配色一致，在原始尺寸下主体可辨认。")
                review.get_by_role("button", name="批准素材", exact=True).click()
                expect(page.locator(".inspector-status .badge")).to_have_text("已批准")
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "inspector.png"), full_page=True)
                page.get_by_role("button", name="关闭对话框").click()

                # A published style never silently upgrades an existing asset.
                page.get_by_role("button", name="美术方向", exact=True).click()
                page.get_by_role("button", name="发布风格版本", exact=True).click()
                page.get_by_label("方向概述").fill("小尺寸可读，苔绿与蜂蜜金；新版本保留已有资产的固定方向。")
                page.get_by_role("button", name="发布新版本", exact=True).click()
                expect(page.locator(".version-button")).to_have_count(2)
                page.get_by_role("button", name="资产工作台", exact=True).click()
                expect(page.locator(".asset-card").first).to_contain_text("风格 v1")

                # Build a complete new asset using real procedural output.
                page.get_by_role("button", name="新建资产", exact=True).click()
                page.get_by_label("素材名称", exact=True).fill("测试星标")
                page.get_by_label("素材标识", exact=True).fill("browser-star")
                page.get_by_label("创作要求", exact=True).fill("一枚透明背景的引路星，轮廓清晰。")
                page.locator("#dialog summary", has_text="生产细节与依赖").click()
                page.get_by_label("程序化素材配方").select_option("star")
                page.get_by_role("button", name="建立资产任务", exact=True).click()
                expect(page.locator("#dialog-title")).to_have_text("测试星标")
                page.get_by_label("生成方式").select_option("procedural")
                page.get_by_role("button", name="开始制作", exact=True).click()
                expect(page.locator(".visual-review")).to_be_visible(timeout=20000)
                page.locator(".visual-review").get_by_label("判断与修改理由").fill("新的星标保持独立透明边缘，适合界面中使用。")
                page.locator(".visual-review").get_by_role("button", name="批准素材", exact=True).click()
                expect(page.locator(".inspector-status .badge")).to_have_text("已批准")
                page.get_by_role("button", name="修改要求", exact=True).click()
                page.get_by_label("创作要求", exact=True).fill("下一轮修订：引路星保持完整轮廓，使用更简洁的局部装饰。")
                page.get_by_role("button", name="保存创作要求", exact=True).click()
                expect(page.locator(".inspector-status .badge")).to_have_text("需要更新")
                page.get_by_role("button", name="关闭对话框").click()

                # Manual flow ships a frozen brief and accepts a real raster upload.
                page.get_by_role("button", name="日光晶石，待评审，打开详情").click()
                page.get_by_label("生成方式").select_option("external")
                page.get_by_role("button", name="开始制作", exact=True).click()
                expect(page.get_by_label("上传已完成的素材")).to_be_visible(timeout=20000)
                with page.expect_download() as download_info:
                    page.get_by_role("button", name="下载生成简报", exact=True).click()
                packet = download_info.value
                packet.save_as(root / "brief.zip")
                with zipfile.ZipFile(root / "brief.zip") as archive:
                    assert any(name.endswith("brief.json") for name in archive.namelist())
                image = Image.new("RGBA", (128, 128))
                draw = ImageDraw.Draw(image)
                draw.polygon([(64, 18), (108, 62), (64, 110), (20, 62)], fill="#e6b74c", outline="#294d38", width=5)
                image.save(root / "manual-gem.png")
                page.get_by_label("上传已完成的素材").set_input_files(root / "manual-gem.png")
                page.get_by_role("button", name="导入并检查", exact=True).click()
                expect(page.locator(".visual-review")).to_be_visible()
                page.locator(".visual-review").get_by_label("判断与修改理由").fill("上传结果完整，作为测试导入记录保留。")
                page.locator(".visual-review").get_by_role("button", name="要求修改", exact=True).click()
                expect(page.locator(".inspector-status .badge")).to_have_text("待修改")
                page.get_by_role("button", name="关闭对话框").click()

                # Blind evaluation submits all dimensions, then displays final records.
                page.get_by_role("button", name="评审与比较", exact=True).click()
                page.get_by_role("button", name="新建盲评", exact=True).click()
                choices = page.locator(".candidate-choice input")
                choices.nth(0).check()
                choices.nth(1).check()
                page.get_by_role("button", name="冻结并建立盲评", exact=True).click()
                expect(page.locator(".blind-candidate")).to_have_count(2)
                for card in page.locator(".blind-candidate").all():
                    for control in card.locator("select").all():
                        control.select_option("4")
                    card.locator("textarea").fill("主体清晰；本次评分仅验证界面操作，不用于判断实际质量排名。")
                page.get_by_role("button", name="提交本轮评审", exact=True).click()
                expect(page.get_by_text("本轮评分已提交。记录来自声明的评审者身份。", exact=True)).to_be_visible()
                page.get_by_role("button", name="关闭对话框").click()

                # Create/download/validate a complete generic package.
                page.get_by_role("button", name="引擎交付", exact=True).click()
                page.get_by_role("button", name="创建资产包", exact=True).first.click()
                page.get_by_label("交付目标", exact=True).select_option("generic")
                page.locator("#dialog").get_by_role("button", name="创建资产包", exact=True).click()
                expect(page.locator(".export-record")).to_have_count(1)
                with page.expect_download() as download_info:
                    page.get_by_role("button", name="下载资产包", exact=True).click()
                download_info.value.save_as(root / "export.zip")
                with zipfile.ZipFile(root / "export.zip") as archive:
                    assert "manifest.json" in archive.namelist()
                    assert any(name.endswith(".png") for name in archive.namelist())
                page.get_by_role("button", name="执行验收", exact=True).click()
                expect(page.locator(".export-validation .badge")).to_have_text("验收通过")
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / "delivery.png"), full_page=True)

                # Budget changes and mobile layout are usable through the same UI.
                page.get_by_role("button", name="项目设置", exact=True).click()
                page.get_by_label("项目预算（美元）").fill("30")
                page.get_by_role("button", name="保存项目设置", exact=True).click()
                page.get_by_role("button", name="资产工作台", exact=True).click()
                expect(page.locator(".budget-stat")).to_contain_text("预算 $30.00")
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(200)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "mobile horizontal overflow"
                if args.screenshots:
                    expect(page.locator(".toast")).to_have_count(0, timeout=6000)
                    page.screenshot(path=str(args.screenshots / "mobile.png"), full_page=True)
                page.get_by_role("button", name="项目设置", exact=True).click()
                expect(page.locator("#dialog")).to_be_visible()
                assert page.evaluate("document.querySelector('dialog').getBoundingClientRect().right <= innerWidth"), "mobile dialog overflow"
                assert not errors, errors
                print(json.dumps({"passed": True, "flows": ["demo", "technical-review", "visual-approval", "style-version-freeze", "asset-create", "procedural-job", "spec-revision", "external-brief", "image-ingest", "blind-evaluation", "export-download", "export-validation", "budget-update", "responsive-layout"], "browser_errors": errors}, ensure_ascii=False, indent=2))
                browser.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    main()
