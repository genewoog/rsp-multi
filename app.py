from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent


def load_web_assets(
    html_name: str = "가위바위보뼈대.html",
    css_name: str = "style.css",
    js_name: str = "app.js",
) -> dict[str, str]:
    """HTML, CSS, JS 파일을 각각 읽어 딕셔너리로 반환합니다."""
    html_path = BASE_DIR / html_name
    css_path = BASE_DIR / css_name
    js_path = BASE_DIR / js_name

    return {
        "html": html_path.read_text(encoding="utf-8") if html_path.exists() else "",
        "css": css_path.read_text(encoding="utf-8") if css_path.exists() else "",
        "js": js_path.read_text(encoding="utf-8") if js_path.exists() else "",
    }


def build_page_html(assets: dict[str, str]) -> str:
    """불러온 HTML에 CSS와 JS를 주입해 완성된 HTML 문자열을 만듭니다."""
    html = assets["html"]
    css = assets["css"]
    js = assets["js"]

    if css:
        style_block = f"<style>\n{css}\n</style>"
        html = html.replace("</head>", f"{style_block}\n</head>", 1) if "</head>" in html else style_block + "\n" + html

    if js:
        script_block = f"<script>\n{js}\n</script>"
        html = html.replace("</body>", f"{script_block}\n</body>", 1) if "</body>" in html else html + "\n" + script_block

    return html


def main() -> None:
    st.set_page_config(page_title="가위바위보 멀티플레이", layout="centered")
    assets = load_web_assets()
    page_html = build_page_html(assets)
    components.html(page_html, height=920, scrolling=True)


if __name__ == "__main__":
    main()
