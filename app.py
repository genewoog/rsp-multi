from __future__ import annotations

import re
import secrets
import sqlite3
import string
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "rooms.sqlite3"
ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOM_CODE_LENGTH = 6
ROOM_TTL_HOURS = 24
MAX_PLAYERS = 16
MODE_LABELS = {"tournament": "토너먼트", "order": "오더제"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with db_connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS rooms (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                mode TEXT NOT NULL CHECK(mode IN ('tournament', 'order')),
                host_nickname TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_activity TEXT NOT NULL,
                is_open INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS participants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_code TEXT NOT NULL REFERENCES rooms(code) ON DELETE CASCADE,
                nickname TEXT NOT NULL,
                joined_at TEXT NOT NULL,
                UNIQUE(room_code, nickname)
            );
            CREATE INDEX IF NOT EXISTS idx_rooms_open_activity
                ON rooms(is_open, last_activity);
            """
        )
        expire_old_rooms(conn)


def expire_old_rooms(conn: sqlite3.Connection | None = None) -> None:
    cutoff = (utc_now() - timedelta(hours=ROOM_TTL_HOURS)).isoformat()
    if conn is not None:
        conn.execute(
            "UPDATE rooms SET is_open = 0 WHERE last_activity < ? AND is_open = 1",
            (cutoff,),
        )
        return
    with db_connect() as db:
        db.execute(
            "UPDATE rooms SET is_open = 0 WHERE last_activity < ? AND is_open = 1",
            (cutoff,),
        )


def clean_text(value: str, limit: int = 20) -> str:
    return " ".join(value.strip().split())[:limit]


def create_room(nickname: str, room_name: str, mode: str) -> str:
    nickname = clean_text(nickname)
    room_name = clean_text(room_name, 32) or f"{nickname}의 방"
    if not nickname:
        raise ValueError("닉네임을 입력해 주세요.")
    if mode not in MODE_LABELS:
        raise ValueError("올바른 게임 방식을 선택해 주세요.")

    now = utc_now().isoformat()
    with db_connect() as conn:
        for _ in range(20):
            code = "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(ROOM_CODE_LENGTH))
            try:
                conn.execute(
                    """INSERT INTO rooms
                       (code, name, mode, host_nickname, created_at, last_activity, is_open)
                       VALUES (?, ?, ?, ?, ?, ?, 1)""",
                    (code, room_name, mode, nickname, now, now),
                )
                conn.execute(
                    "INSERT INTO participants (room_code, nickname, joined_at) VALUES (?, ?, ?)",
                    (code, nickname, now),
                )
                return code
            except sqlite3.IntegrityError:
                continue
    raise RuntimeError("방 코드를 만들지 못했습니다. 다시 시도해 주세요.")


def join_room(code: str, nickname: str) -> None:
    code = re.sub(r"[^A-Z0-9]", "", code.upper())
    nickname = clean_text(nickname)
    if not nickname:
        raise ValueError("닉네임을 입력해 주세요.")
    if len(code) != ROOM_CODE_LENGTH:
        raise ValueError("방 코드는 6자리로 입력해 주세요.")

    now = utc_now().isoformat()
    with db_connect() as conn:
        room = conn.execute(
            "SELECT code FROM rooms WHERE code = ? AND is_open = 1", (code,)
        ).fetchone()
        if room is None:
            raise ValueError("방을 찾을 수 없거나 이미 닫힌 방입니다.")

        existing = conn.execute(
            "SELECT id FROM participants WHERE room_code = ? AND nickname = ?",
            (code, nickname),
        ).fetchone()
        if existing is None:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM participants WHERE room_code = ?", (code,)
            ).fetchone()["n"]
            if count >= MAX_PLAYERS:
                raise ValueError(f"이 방은 최대 {MAX_PLAYERS}명까지 참여할 수 있습니다.")
            conn.execute(
                "INSERT INTO participants (room_code, nickname, joined_at) VALUES (?, ?, ?)",
                (code, nickname, now),
            )
        conn.execute(
            "UPDATE rooms SET last_activity = ? WHERE code = ?", (now, code)
        )


def list_rooms(search: str = "") -> list[sqlite3.Row]:
    expire_old_rooms()
    term = f"%{clean_text(search, 32)}%"
    with db_connect() as conn:
        return conn.execute(
            """
            SELECT r.code, r.name, r.mode, r.host_nickname, r.last_activity,
                   COUNT(p.id) AS player_count
            FROM rooms r
            LEFT JOIN participants p ON p.room_code = r.code
            WHERE r.is_open = 1 AND (r.name LIKE ? OR r.host_nickname LIKE ? OR r.code LIKE ?)
            GROUP BY r.code
            ORDER BY r.last_activity DESC
            LIMIT 50
            """,
            (term, term, term),
        ).fetchall()


def get_room(code: str) -> sqlite3.Row | None:
    with db_connect() as conn:
        return conn.execute(
            """SELECT r.*, COUNT(p.id) AS player_count
               FROM rooms r LEFT JOIN participants p ON p.room_code = r.code
               WHERE r.code = ? GROUP BY r.code""",
            (code,),
        ).fetchone()


def get_participants(code: str) -> list[str]:
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT nickname FROM participants WHERE room_code = ? ORDER BY joined_at, id",
            (code,),
        ).fetchall()
        return [row["nickname"] for row in rows]


def load_assets() -> tuple[str, str]:
    html = (BASE_DIR / "가위바위보뼈대.html").read_text(encoding="utf-8")
    css = (BASE_DIR / "style.css").read_text(encoding="utf-8")
    header_match = re.search(r"<header[^>]*>.*?</header>", html, flags=re.S | re.I)
    header_html = header_match.group(0) if header_match else "<header><h1>가위바위보 멀티플레이</h1></header>"
    return header_html, css


def inject_css(css: str) -> None:
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def render_copy_code(code: str) -> None:
    js = (BASE_DIR / "app.js").read_text(encoding="utf-8")
    safe_code = escape(code)
    html = f"""
    <div class="copy-code-wrap">
      <span class="copy-code-value">{safe_code}</span>
      <button class="copy-code-button" id="copy-room-code" type="button">코드 복사</button>
      <span class="copy-feedback" id="copy-feedback" aria-live="polite"></span>
    </div>
    <script>{js}</script>
    """
    components.html(html, height=58, scrolling=False)


def show_room(code: str) -> None:
    room = get_room(code)
    if room is None or not room["is_open"]:
        st.session_state.active_room = None
        st.error("방이 존재하지 않거나 닫혔습니다.")
        return

    st.subheader("접속 중인 방")
    st.markdown(f"**{room['name']}** · {MODE_LABELS[room['mode']]}")
    st.caption(f"방장: {room['host_nickname']} · 참가자: {room['player_count']} / {MAX_PLAYERS}명")
    st.write("방 코드")
    render_copy_code(code)
    st.write("참가자")
    names = get_participants(code)
    st.write(" · ".join(names) if names else "아직 참가자가 없습니다.")
    st.caption("방 정보는 이 앱이 실행 중인 서버의 SQLite 데이터베이스에 저장됩니다.")


def main() -> None:
    st.set_page_config(page_title="가위바위보 멀티플레이", page_icon="✊", layout="centered")
    init_db()
    header_html, css = load_assets()
    inject_css(css)
    st.markdown(header_html, unsafe_allow_html=True)

    if "active_room" not in st.session_state:
        st.session_state.active_room = None
    if "notice" in st.session_state:
        st.success(st.session_state.pop("notice"))

    create_tab, join_tab, search_tab = st.tabs(["방 만들기", "코드로 접속", "방 검색"])

    with create_tab:
        st.subheader("새로운 방 만들기")
        with st.form("create_room_form", clear_on_submit=False):
            host_nickname = st.text_input("방장 닉네임", max_chars=20, placeholder="닉네임")
            room_name = st.text_input("방 이름", max_chars=32, placeholder="예: 친구들과 한판")
            mode = st.selectbox(
                "게임 방식", options=["tournament", "order"],
                format_func=lambda value: MODE_LABELS[value],
            )
            create_submitted = st.form_submit_button("방 생성하기", use_container_width=True)
        if create_submitted:
            try:
                code = create_room(host_nickname, room_name, mode)
                st.session_state.active_room = code
                st.session_state.notice = f"방이 생성되었습니다. 초대 코드: {code}"
                st.rerun()
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))

    with join_tab:
        st.subheader("초대 코드로 입장")
        with st.form("join_room_form"):
            guest_nickname = st.text_input("참여자 닉네임", max_chars=20, key="join_nickname")
            room_code = st.text_input("방 코드", max_chars=6, placeholder="6자리 코드", key="join_code")
            join_submitted = st.form_submit_button("방 입장하기", use_container_width=True)
        if join_submitted:
            try:
                join_room(room_code, guest_nickname)
                st.session_state.active_room = re.sub(r"[^A-Z0-9]", "", room_code.upper())
                st.session_state.notice = "방에 입장했습니다."
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

    with search_tab:
        st.subheader("공개된 방 찾기")
        search_term = st.text_input("방 이름, 방장 또는 코드 검색", placeholder="검색어 입력")
        rooms = list_rooms(search_term)
        if not rooms:
            st.info("검색 조건에 맞는 공개 방이 없습니다.")
        else:
            for room in rooms:
                with st.container(border=True):
                    left, right = st.columns([4, 1])
                    with left:
                        st.markdown(f"**{room['name']}**")
                        st.caption(
                            f"방장 {room['host_nickname']} · {MODE_LABELS[room['mode']]} "
                            f"· {room['player_count']}/{MAX_PLAYERS}명 · 코드 {room['code']}"
                        )
                    with right:
                        if st.button("입장", key=f"enter_{room['code']}", use_container_width=True):
                            st.session_state.selected_room_to_join = room["code"]
                    if st.session_state.get("selected_room_to_join") == room["code"]:
                        with st.form(f"search_join_{room['code']}"):
                            search_nickname = st.text_input(
                                "입장할 닉네임", max_chars=20, key=f"nick_{room['code']}"
                            )
                            confirm = st.form_submit_button("이 방에 접속")
                        if confirm:
                            try:
                                join_room(room["code"], search_nickname)
                                st.session_state.active_room = room["code"]
                                st.session_state.selected_room_to_join = None
                                st.session_state.notice = f"{room['name']} 방에 입장했습니다."
                                st.rerun()
                            except ValueError as exc:
                                st.error(str(exc))

    st.divider()
    active_room = st.session_state.get("active_room")
    if active_room:
        show_room(active_room)
    else:
        st.caption("방을 만들거나 코드 또는 검색으로 접속하면 이곳에 방 정보가 표시됩니다.")

    st.caption("방은 마지막 활동 후 24시간이 지나면 검색 목록에서 자동으로 닫힙니다.")


if __name__ == "__main__":
    main()
