const createRoomForm = document.getElementById("create-room-form");
const joinRoomForm = document.getElementById("join-room-form");
const hostNicknameInput = document.getElementById("host-nickname");
const gameModeSelect = document.getElementById("game-mode");
const guestNicknameInput = document.getElementById("guest-nickname");
const roomCodeInput = document.getElementById("room-code");
const statusMessage = document.getElementById("status-message");
const modeItems = document.querySelectorAll('li[data-mode]');

const lobbyState = {
  action: null, // "create" | "join"
  nickname: "",
  mode: "tournament",
  roomCode: "",
};

const MODE_LABELS = {
  tournament: "토너먼트",
  order: "오더제",
};

function generateRoomCode(length = 6) {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let code = "";
  for (let i = 0; i < length; i += 1) {
    const idx = Math.floor(Math.random() * chars.length);
    code += chars[idx];
  }
  return code;
}

function showStatus(text, isError = false) {
  if (!statusMessage) return;
  statusMessage.textContent = text;
  statusMessage.classList.add("is-visible");
  statusMessage.classList.toggle("is-error", isError);
}

function highlightSelectedMode(mode) {
  modeItems.forEach((item) => {
    item.classList.toggle("is-selected", item.dataset.mode === mode);
  });
}

if (gameModeSelect) {
  highlightSelectedMode(gameModeSelect.value);
  gameModeSelect.addEventListener("change", (event) => {
    highlightSelectedMode(event.target.value);
  });
}

if (roomCodeInput) {
  roomCodeInput.addEventListener("input", () => {
    roomCodeInput.value = roomCodeInput.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  });
}

if (createRoomForm) {
  createRoomForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const nickname = hostNicknameInput.value.trim();
    const mode = gameModeSelect.value;

    if (!nickname) {
      showStatus("방장 닉네임을 입력해 주세요.", true);
      hostNicknameInput.focus();
      return;
    }

    const roomCode = generateRoomCode();
    lobbyState.action = "create";
    lobbyState.nickname = nickname;
    lobbyState.mode = mode;
    lobbyState.roomCode = roomCode;

    showStatus(
      `[${MODE_LABELS[mode] || mode}] 방이 생성되었습니다. 방 코드: ${roomCode} (방장: ${nickname})`
    );
  });
}

if (joinRoomForm) {
  joinRoomForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const nickname = guestNicknameInput.value.trim();
    const roomCode = roomCodeInput.value.trim().toUpperCase();

    if (!nickname) {
      showStatus("참여자 닉네임을 입력해 주세요.", true);
      guestNicknameInput.focus();
      return;
    }

    if (roomCode.length < 4) {
      showStatus("방 코드를 4자 이상 입력해 주세요.", true);
      roomCodeInput.focus();
      return;
    }

    lobbyState.action = "join";
    lobbyState.nickname = nickname;
    lobbyState.roomCode = roomCode;

    showStatus(`${roomCode} 방에 '${nickname}' 님으로 입장 준비가 완료되었습니다.`);
  });
}
