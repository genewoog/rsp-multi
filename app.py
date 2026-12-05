from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "rooms.sqlite3"
ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOM_CODE_LENGTH = 6
ROOM_TTL_HOURS = 24
PRESENCE_TIMEOUT_SECONDS = 90
MAX_PLAYERS = 16
MODE_LABELS = {"tournament": "토너먼트", "order": "오더제"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp() -> str:
    return utc_now().isoformat()


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    now = timestamp()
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
                joined_at TEXT NOT NULL
            );
            """
        )

        # 기존 SQLite 데이터베이스를 유지하면서 필요한 열만 추가합니다.
        room_columns = {row["name"] for row in conn.execute("PRAGMA table_info(rooms)")}
        if "host_token" not in room_columns:
            conn.execute("ALTER TABLE rooms ADD COLUMN host_token TEXT NOT NULL DEFAULT ''")

        participant_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(participants)")
        }
        if "token" not in participant_columns:
            conn.execute("ALTER TABLE participants ADD COLUMN token TEXT NOT NULL DEFAULT ''")
        if "last_seen" not in participant_columns:
            conn.execute("ALTER TABLE participants ADD COLUMN last_seen TEXT NOT NULL DEFAULT ''")

        # 이전 버전에서 만들어진 참가자에게 복귀용 식별 토큰을 부여합니다.
        # 기존 행들의 빈 토큰을 먼저 채운 뒤 UNIQUE 인덱스를 생성해야 마이그레이션이 안전합니다.
        old_rows = conn.execute(
            "SELECT id FROM participants WHERE token = '' OR last_seen = ''"
        ).fetchall()
        for row in old_rows:
            conn.execute(
                "UPDATE participants SET token = ?, last_seen = ? WHERE id = ?",
                (secrets.token_urlsafe(24), now, row["id"]),
            )

        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_participant_token ON participants(token)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_participant_room_seen "
            "ON participants(room_code, last_seen)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rooms_open_activity ON rooms(is_open, last_activity)"
        )

        # 이전 버전의 방에는 방장 토큰이 없으므로 첫 참가자를 방장으로 지정합니다.
        old_rooms = conn.execute(
            "SELECT code FROM rooms WHERE host_token = ''"
        ).fetchall()
        for room in old_rooms:
            host = conn.execute(
                "SELECT token, nickname FROM participants WHERE room_code = ? "
                "ORDER BY id LIMIT 1",
                (room["code"],),
            ).fetchone()
            if host:
                conn.execute(
                    "UPDATE rooms SET host_token = ?, host_nickname = ? WHERE code = ?",
                    (host["token"], host["nickname"], room["code"]),
                )
            else:
                conn.execute("UPDATE rooms SET is_open = 0 WHERE code = ?", (room["code"],))

    cleanup_stale_participants()


def clean_text(value: str, limit: int = 20) -> str:
    return " ".join((value or "").strip().split())[:limit]


def normalized_code(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def create_room(nickname: str, room_name: str, mode: str) -> tuple[str, str]:
    nickname = clean_text(nickname)
    room_name = clean_text(room_name, 32) or f"{nickname}의 방"
    if not nickname:
        raise ValueError("방장 닉네임을 입력해 주세요.")
    if mode not in MODE_LABELS:
        raise ValueError("올바른 게임 방식을 선택해 주세요.")

    now = timestamp()
    token = secrets.token_urlsafe(24)
    with db_connect() as conn:
        for _ in range(30):
            code = "".join(
                secrets.choice(ROOM_CODE_ALPHABET) for _ in range(ROOM_CODE_LENGTH)
            )
            try:
                conn.execute(
                    """INSERT INTO rooms
                       (code, name, mode, host_nickname, created_at, last_activity,
                        is_open, host_token)
                       VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
                    (code, room_name, mode, nickname, now, now, token),
                )
                conn.execute(
                    """INSERT INTO participants
                       (room_code, nickname, joined_at, token, last_seen)
                       VALUES (?, ?, ?, ?, ?)""",
                    (code, nickname, now, token, now),
                )
                return code, token
            except sqlite3.IntegrityError:
                continue
    raise RuntimeError("방 코드를 만들지 못했습니다. 다시 시도해 주세요.")


def join_room(code: str, nickname: str) -> tuple[str, str]:
    code = normalized_code(code)
    nickname = clean_text(nickname)
    if not nickname:
        raise ValueError("닉네임을 입력해 주세요.")
    if len(code) != ROOM_CODE_LENGTH:
        raise ValueError("방 코드는 6자리로 입력해 주세요.")

    now = timestamp()
    token = secrets.token_urlsafe(24)
    with db_connect() as conn:
        room = conn.execute(
            "SELECT code FROM rooms WHERE code = ? AND is_open = 1", (code,)
        ).fetchone()
        if room is None:
            raise ValueError("방을 찾을 수 없거나 이미 닫힌 방입니다.")

        count = conn.execute(
            "SELECT COUNT(*) AS n FROM participants WHERE room_code = ?", (code,)
        ).fetchone()["n"]
        if count >= MAX_PLAYERS:
            raise ValueError(f"이 방은 최대 {MAX_PLAYERS}명까지 참여할 수 있습니다.")

        conn.execute(
            """INSERT INTO participants
               (room_code, nickname, joined_at, token, last_seen)
               VALUES (?, ?, ?, ?, ?)""",
            (code, nickname, now, token, now),
        )
        conn.execute(
            "UPDATE rooms SET last_activity = ? WHERE code = ?", (now, code)
        )
    return code, token


def cleanup_stale_participants() -> None:
    cutoff = (utc_now() - timedelta(seconds=PRESENCE_TIMEOUT_SECONDS)).isoformat()
    now = timestamp()
    with db_connect() as conn:
        stale_rooms = conn.execute(
            """SELECT DISTINCT room_code FROM participants
               WHERE last_seen < ?""",
            (cutoff,),
        ).fetchall()

        for item in stale_rooms:
            code = item["room_code"]
            room = conn.execute(
                "SELECT host_token FROM rooms WHERE code = ? AND is_open = 1",
                (code,),
            ).fetchone()
            if room is None:
                continue

            stale_host = conn.execute(
                "SELECT 1 FROM participants WHERE room_code = ? AND token = ? "
                "AND last_seen < ?",
                (code, room["host_token"], cutoff),
            ).fetchone()

            conn.execute(
                "DELETE FROM participants WHERE room_code = ? AND last_seen < ?",
                (code, cutoff),
            )

            if stale_host:
                successor = conn.execute(
                    "SELECT token, nickname FROM participants WHERE room_code = ? "
                    "ORDER BY RANDOM() LIMIT 1",
                    (code,),
                ).fetchone()
                if successor:
                    conn.execute(
                        "UPDATE rooms SET host_token = ?, host_nickname = ?, last_activity = ? "
                        "WHERE code = ?",
                        (successor["token"], successor["nickname"], now, code),
                    )
                else:
                    conn.execute(
                        "UPDATE rooms SET is_open = 0, host_token = '' WHERE code = ?",
                        (code,),
                    )

            remaining = conn.execute(
                "SELECT COUNT(*) AS n FROM participants WHERE room_code = ?", (code,)
            ).fetchone()["n"]
            if remaining == 0:
                conn.execute(
                    "UPDATE rooms SET is_open = 0, host_token = '' WHERE code = ?",
                    (code,),
                )

        expired_cutoff = (utc_now() - timedelta(hours=ROOM_TTL_HOURS)).isoformat()
        conn.execute(
            "UPDATE rooms SET is_open = 0 WHERE is_open = 1 AND last_activity < ?",
            (expired_cutoff,),
        )


def touch_participant(code: str, token: str) -> bool:
    now = timestamp()
    with db_connect() as conn:
        result = conn.execute(
            "UPDATE participants SET last_seen = ? "
            "WHERE room_code = ? AND token = ?",
            (now, code, token),
        )
        if result.rowcount:
            conn.execute(
                "UPDATE rooms SET last_activity = ? WHERE code = ? AND is_open = 1",
                (now, code),
            )
            return True
    return False


def get_room(code: str) -> sqlite3.Row | None:
    with db_connect() as conn:
        return conn.execute(
            """SELECT r.*, COUNT(p.id) AS player_count
               FROM rooms r LEFT JOIN participants p ON p.room_code = r.code
               WHERE r.code = ? AND p.last_seen >= ?
               GROUP BY r.code""",
            (code, (utc_now() - timedelta(seconds=PRESENCE_TIMEOUT_SECONDS)).isoformat()),
        ).fetchone()


def get_participants(code: str) -> list[sqlite3.Row]:
    cutoff = (utc_now() - timedelta(seconds=PRESENCE_TIMEOUT_SECONDS)).isoformat()
    with db_connect() as conn:
        return conn.execute(
            """SELECT token, nickname FROM participants
               WHERE room_code = ? AND last_seen >= ?
               ORDER BY joined_at, id""",
            (code, cutoff),
        ).fetchall()


def list_rooms(search: str = "") -> list[sqlite3.Row]:
    cleanup_stale_participants()
    term = f"%{clean_text(search, 32)}%"
    cutoff = (utc_now() - timedelta(seconds=PRESENCE_TIMEOUT_SECONDS)).isoformat()
    with db_connect() as conn:
        return conn.execute(
            """
            SELECT r.code, r.name, r.mode, r.host_nickname,
                   COUNT(p.id) AS player_count
            FROM rooms r
            LEFT JOIN participants p
              ON p.room_code = r.code AND p.last_seen >= ?
            WHERE r.is_open = 1
              AND (r.name LIKE ? OR r.host_nickname LIKE ? OR r.code LIKE ?)
            GROUP BY r.code
            ORDER BY r.last_activity DESC
            LIMIT 50
            """,
            (cutoff, term, term, term),
        ).fetchall()


def set_room_url(code: str, token: str) -> None:
    st.query_params["room"] = code
    st.query_params["player"] = token


def clear_room_url() -> None:
    for key in ("room", "player"):
        if key in st.query_params:
            del st.query_params[key]


def leave_room(code: str, token: str) -> None:
    now = timestamp()
    with db_connect() as conn:
        room = conn.execute(
            "SELECT host_token FROM rooms WHERE code = ? AND is_open = 1", (code,)
        ).fetchone()
        if room is None:
            return

        is_host = room["host_token"] == token
        conn.execute(
            "DELETE FROM participants WHERE room_code = ? AND token = ?",
            (code, token),
        )

        if is_host:
            successor = conn.execute(
                "SELECT token, nickname FROM participants WHERE room_code = ? "
                "ORDER BY RANDOM() LIMIT 1",
                (code,),
            ).fetchone()
            if successor:
                conn.execute(
                    "UPDATE rooms SET host_token = ?, host_nickname = ?, last_activity = ? "
                    "WHERE code = ?",
                    (successor["token"], successor["nickname"], now, code),
                )
            else:
                conn.execute(
                    "UPDATE rooms SET is_open = 0, host_token = '' WHERE code = ?",
                    (code,),
                )
        else:
            remaining = conn.execute(
                "SELECT COUNT(*) AS n FROM participants WHERE room_code = ?", (code,)
            ).fetchone()["n"]
            if remaining == 0:
                conn.execute(
                    "UPDATE rooms SET is_open = 0, host_token = '' WHERE code = ?", (code,)
                )


def load_css() -> str:
    return (BASE_DIR / "style.css").read_text(encoding="utf-8")


def inject_css(css: str) -> None:
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def render_header() -> None:
    html = (BASE_DIR / "가위바위보뼈대.html").read_text(encoding="utf-8")
    match = re.search(r"<header[^>]*>.*?</header>", html, flags=re.S | re.I)
    header = match.group(0) if match else "<header><h1>가위바위보 멀티플레이</h1></header>"
    st.markdown(header, unsafe_allow_html=True)


@st.fragment(run_every="3s")
def live_room_panel(code: str, token: str) -> None:
    if not touch_participant(code, token):
        st.warning("접속 정보가 만료되었거나 방에서 나간 상태입니다. 방 검색 또는 초대 코드로 다시 접속해 주세요.")
        if st.button("로비로 돌아가기", key="return_lobby"):
            clear_room_url()
            st.rerun()
        return

    cleanup_stale_participants()
    room = get_room(code)
    if room is None or not room["is_open"]:
        st.error("방이 닫혔거나 존재하지 않습니다.")
        if st.button("로비로 돌아가기", key="closed_return_lobby"):
            clear_room_url()
            st.rerun()
        return

    participants = get_participants(code)
    is_host = room["host_token"] == token

    st.subheader("현재 접속 중인 방")
    st.markdown(f"### {escape(room['name'])}")
    st.caption(
        f"{MODE_LABELS[room['mode']]} · 방 코드 {code} · "
        f"접속자 {len(participants)} / {MAX_PLAYERS}명"
    )
    st.markdown("**초대 코드**")
    st.code(code, language=None)
    if is_host:
        st.success("당신은 현재 방장입니다.")
    else:
        st.info(f"현재 방장: {room['host_nickname']}")

    st.markdown("#### 접속자 목록")
    for person in participants:
        host_mark = " 👑 방장" if person["token"] == room["host_token"] else ""
        st.markdown(
            f'<div class="player-row"><span class="player-dot"></span>'
            f'<span class="player-name">{escape(person["nickname"])}</span>'
            f'<span class="player-role">{host_mark}</span></div>',
            unsafe_allow_html=True,
        )

    st.caption("접속자 현황은 약 3초마다 자동 갱신됩니다. 일시적인 연결 끊김은 90초 동안 기다립니다.")
    st.divider()
    if st.button("방 나가기", key=f"leave_{code}_{token}", type="secondary"):
        leave_room(code, token)
        clear_room_url()
        st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="가위바위보 멀티플레이",
        page_icon="✊",
        layout="centered",
    )
    init_db()
    inject_css(load_css())
    render_header()

    current_code = normalized_code(st.query_params.get("room", ""))
    current_token = st.query_params.get("player", "")

    if current_code and current_token:
        live_room_panel(current_code, current_token)
        return

    create_tab, join_tab, search_tab = st.tabs(
        ["방 만들기", "코드로 접속", "방 검색"]
    )

    with create_tab:
        st.subheader("새로운 방 만들기")
        with st.form("create_room_form"):
            host_nickname = st.text_input(
                "방장 닉네임", max_chars=20, placeholder="닉네임"
            )
            room_name = st.text_input(
                "방 이름", max_chars=32, placeholder="예: 친구들과 한판"
            )
            mode = st.selectbox(
                "게임 방식",
                options=["tournament", "order"],
                format_func=lambda value: MODE_LABELS[value],
            )
            submitted = st.form_submit_button("방 생성하기", use_container_width=True)
        if submitted:
            try:
                code, token = create_room(host_nickname, room_name, mode)
                set_room_url(code, token)
                st.rerun()
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))

    with join_tab:
        st.subheader("초대 코드로 입장")
        with st.form("join_room_form"):
            nickname = st.text_input(
                "참여자 닉네임", max_chars=20, placeholder="닉네임"
            )
            code_input = st.text_input(
                "방 코드", max_chars=6, placeholder="6자리 초대 코드"
            )
            submitted = st.form_submit_button("방 입장하기", use_container_width=True)
        if submitted:
            try:
                code, token = join_room(code_input, nickname)
                set_room_url(code, token)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

    with search_tab:
        st.subheader("공개된 방 찾기")
        search_term = st.text_input(
            "방 이름, 방장 또는 코드 검색", placeholder="검색어 입력"
        )
        rooms = list_rooms(search_term)
        if not rooms:
            st.info("검색 조건에 맞는 공개 방이 없습니다.")
        for room in rooms:
            with st.container(border=True):
                left, right = st.columns([4, 1])
                with left:
                    st.markdown(f"**{escape(room['name'])}**")
                    st.caption(
                        f"방장 {room['host_nickname']} · {MODE_LABELS[room['mode']]} · "
                        f"{room['player_count']}/{MAX_PLAYERS}명 · 코드 {room['code']}"
                    )
                with right:
                    if st.button(
                        "입장",
                        key=f"enter_{room['code']}",
                        use_container_width=True,
                    ):
                        st.session_state[f"join_selected_{room['code']}"] = True

                if st.session_state.get(f"join_selected_{room['code']}", False):
                    with st.form(f"search_join_{room['code']}"):
                        search_nickname = st.text_input(
                            "입장할 닉네임",
                            max_chars=20,
                            key=f"search_nick_{room['code']}",
                        )
                        confirm = st.form_submit_button("이 방에 접속")
                    if confirm:
                        try:
                            code, token = join_room(room["code"], search_nickname)
                            set_room_url(code, token)
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))

    st.caption("방은 마지막 활동 후 24시간이 지나면 자동으로 닫힙니다.")


if __name__ == "__main__":
    main()
