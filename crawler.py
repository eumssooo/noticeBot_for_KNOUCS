import requests
from bs4 import BeautifulSoup
import json
import os
import re

SEEN_FILE = "seen_ids.json"
# 병행 운영: 값이 설정된 곳에만 전송
SLACK_URLS = [
    ("slack", os.environ.get("SLACK_WEBHOOK_URL")),
    ("slack-gl", os.environ.get("SLACK_WEBHOOK_URL_FOR_GL")),
]
DISCORD_URL = os.environ.get("DISCORD_WEBHOOK_FOR_GL")

# 여러 게시판 등록 - 여기에 원하는 게시판 추가
BOARDS = [
    {
        "name": "KNOU",
        "list_url": "https://www.knou.ac.kr/bbs/knou/51/artclList.do",
        "base_url": "https://www.knou.ac.kr",
        "emoji": "🏫",
    },
    {
        "name": "KNOU CS",
        "list_url": "https://cs.knou.ac.kr/cs1/4812/subview.do",
        "base_url": "https://cs.knou.ac.kr",
        "emoji": "💻",
    },
]

HEADERS = {"User-Agent": "Mozilla/5.0"}


def load_seen_ids():
    """{공지 ID: 제목} 형태로 읽는다."""
    if not os.path.exists(SEEN_FILE):
        return {}
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    # 예전 형식(ID 목록)은 제목을 빈 값으로 변환
    if isinstance(data, list):
        return {notice_id: "" for notice_id in data}
    return data


def save_seen_ids(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=2, sort_keys=True)


def crawl_board(board):
    res = requests.get(board["list_url"], headers=HEADERS, timeout=10)
    res.encoding = "utf-8"
    soup = BeautifulSoup(res.text, "html.parser")

    notices = []
    for a in soup.select("a[href*='artclView.do']"):
        title = a.get_text(strip=True)
        title = re.sub(r"\s*새글\s*$", "", title)
        href = a.get("href")
        if not title or not href:
            continue

        m = re.search(r"/(\d+)/artclView\.do", href)
        if not m:
            continue
        notice_id = f"{board['name']}-{m.group(1)}"

        full_link = href if href.startswith("http") else board["base_url"] + href

        # 작성자 뽑기: 링크가 속한 행(tr)을 찾아서 그 안의 td들을 확인
        row = a.find_parent("tr")
        writer = ""
        if row:
            tds = row.find_all("td")
            # 구조: 번호 | 제목 | 작성자 | 작성일 | 조회수
            if len(tds) >= 3:
                writer = tds[2].get_text(strip=True)

        notices.append({
            "id": notice_id,
            "title": title,
            "link": full_link,
            "writer": writer,
        })

    seen_in_page = set()
    unique = []
    for n in notices:
        if n["id"] not in seen_in_page:
            seen_in_page.add(n["id"])
            unique.append(n)
    return unique


def escape_slack_text(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def send_notice(board, notice):
    head = f"{board['emoji']}"
    writer = f" · {notice['writer']}" if notice.get("writer") else ""
    messages = []
    for name, url in SLACK_URLS:
        if not url:
            continue
        text = (f"{head} *[{board['name']}]* <{notice['link']}|{escape_slack_text(notice['title'])}>"
                f"{escape_slack_text(writer)}")
        messages.append((name, url, {"text": text}))
    if DISCORD_URL:
        content = f"{head} **[{board['name']}]** {notice['title']}{writer}\n<{notice['link']}>"
        messages.append(("discord", DISCORD_URL, {"content": content, "allowed_mentions": {"parse": []}}))

    sent = False
    for name, url, payload in messages:
        try:
            requests.post(url, json=payload, timeout=10).raise_for_status()
            sent = True
        except requests.RequestException as e:
            # 예외 메시지에는 웹훅 URL이 들어갈 수 있어 종류만 출력
            print(f"[{name}] 전송 실패: {type(e).__name__}")
    return sent


def run_test():
    """게시판별 맨 위 공지 1건을 [테스트]로 보낸다. seen_ids.json은 건드리지 않는다."""
    ok = True
    for board in BOARDS:
        try:
            notices = crawl_board(board)
        except Exception as e:
            print(f"[{board['name']}] 크롤링 실패: {e}")
            ok = False
            continue
        test_board = {**board, "name": f"테스트 · {board['name']}"}
        if not notices or not send_notice(test_board, notices[0]):
            print(f"[{board['name']}] 테스트 실패 (공지 {len(notices)}건)")
            ok = False
    if not ok:
        raise SystemExit(1)


def main():
    if os.environ.get("TEST_MODE"):
        run_test()
        return

    seen = load_seen_ids()
    first_run = len(seen) == 0

    for board in BOARDS:
        try:
            notices = crawl_board(board)
        except Exception as e:
            print(f"[{board['name']}] 크롤링 실패: {e}")
            continue

        # 이미 기록된 공지 중 제목이 비어 있으면 채운다
        for n in notices:
            if n["id"] in seen:
                seen[n["id"]] = n["title"]

        new_notices = [n for n in notices if n["id"] not in seen]

        # 첫 실행이면 알림 없이 기록만, 아니면 전송에 성공한 것만 기록
        for n in reversed(new_notices):
            if first_run or send_notice(board, n):
                seen[n["id"]] = n["title"]

    save_seen_ids(seen)


if __name__ == "__main__":
    main()
