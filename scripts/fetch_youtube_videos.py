#!/usr/bin/env python3
"""뉴스패치(@starilbo) 유튜브 RSS에서 '한국어 연예·스포츠' 영상만 골라 videos.json으로 저장한다.

- 한국어 판별: 제목에 한글([가-힣])이 충분히 있고 일본어 가나([\u3040-\u30ff])가 없다.
- 정치·사회·사법·국제분쟁·행정·경제 정책 키워드가 제목/설명에 걸리면 제외.
- 연예·스포츠 키워드가 걸리면 category('연예'|'스포츠')와 함께 포함.
- 애매하면 제외하는 보수적 기준.
- 기존 videos.json이 있으면 id 기준으로 병합(기존 항목 유지, 최신순, 최대 24개).
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

CHANNEL_ID = "UCoe2H-jUtuF1tudH49o1zGQ"
RSS_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "videos.json"
MAX_ITEMS = 24

NS = {
    "a": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}

HANGUL_RE = re.compile(r"[가-힣]")
KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
LATIN_RE = re.compile(r"[A-Za-z]")
TAG_RE = re.compile(r"#\S+")
SOURCE_RE = re.compile(r"(?:영상\s*출처|출처|Video\s*source|Source)\s*[:：]?.*$", re.IGNORECASE)

MIN_HANGUL_CHARS = 4  # 제목에 한글이 이만큼 이상 있어야 한국어 영상으로 본다.

# --- 제외: 정치·사회·사법·국제분쟁·행정·경제 정책 (하나라도 걸리면 제외) ---
EXCLUDE_KEYWORDS = [
    # 정치·행정
    "대법원장", "대법원", "대법관", "탄핵소추", "탄핵", "헌법재판소", "헌재", "헌정",
    "국회", "국회의원", "대통령", "대통령실", "국무총리", "총리", "장관", "청와대",
    "여당", "야당", "더불어민주당", "민주당", "국민의힘", "국힘", "정당", "정치", "정치인", "정치권",
    "선거", "총선", "대선", "지방선거", "개헌", "계엄", "시국선언", "학생총회", "촛불", "민주항쟁",
    "사법부", "법치", "여론조사", "국정감사", "국정조사", "청문회", "예산안",
    # 사법·수사
    "검찰", "검사", "공수처", "특검", "재판", "판결", "선고", "기소", "구속", "영장",
    "법원", "판사", "변호사", "소송", "고소", "고발", "피의자", "체포", "압수수색",
    "수사", "징역", "집행유예", "경찰서", "경찰",
    # 사회·노동
    "파업", "시위", "행진", "집회", "농성", "노조", "노동조합", "단식", "규탄",
    "시민단체", "인권", "차별", "난민", "재개발", "철거",
    # 국제분쟁·안보
    "전쟁", "군사", "미사일", "핵실험", "북핵", "북한", "공습", "드론", "휴전",
    "평화협정", "나토", "NATO", "유엔", "외교", "정상회담", "영토", "분쟁", "테러",
    # 경제 정책
    "관세", "금리", "환율", "부동산", "물가", "인플레이션", "추경", "예산", "세금",
    "감세", "증세", "경제정책", "수출", "무역", "정부",
    # 주요 정치인
    "이재명", "윤석열", "한동훈", "조희대", "문재인", "홍준표", "이준석", "박근혜",
]

# --- 포함: 연예 ---
ENT_KEYWORDS = [
    "결혼", "임신", "출산", "열애", "이별", "결별", "이혼", "재혼", "예비신부", "예비신랑", "신랑", "신부", "태명",
    "배우", "가수", "걸그룹", "보이그룹", "아이돌", "댄서", "예능", "드라마", "영화", "넷플릭스",
    "유튜브", "방송", "컴백", "신곡", "앨범", "콘서트", "시상식", "트로피", "시청률", "화보", "근황",
    "데뷔", "무대", "공연", "뮤지컬", "연예", "연예인", "스타", "출연", "방영", "종영", "캐스팅",
    "케이팝", "K-POP", "팬미팅", "음원", "음반", "뮤직비디오", "개그맨", "코미디언", "방송인",
    "모델", "리메이크", "OST", "웹툰", "라디오", "대상", "수상", "1위",
]

# --- 포함: 스포츠 ---
SPORTS_KEYWORDS = [
    "야구", "프로야구", "축구", "농구", "배구", "골프", "테니스", "올림픽", "월드컵",
    "손흥민", "이강인", "김하성", "이정후", "오타니", "KBO", "MLB", "EPL", "프리미어리그",
    "감독", "선수", "우승", "메달", "K리그", "챔피언스리그", "UFC", "NBA", "MVP", "올스타",
    "홈런", "국가대표", "대표팀", "양궁", "배드민턴", "탁구", "펜싱", "피겨", "쇼트트랙",
    "스키", "바둑", "복싱", "격투",
]


def fetch_rss(url: str = RSS_URL) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; STARILBO-YoutubeSync/1.0; +http://www.starilbo.com/)",
            "Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def parse_entries(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    entries = []
    for e in root.findall("a:entry", NS):
        vid = (e.findtext("yt:videoId", default="", namespaces=NS) or "").strip()
        if not vid:
            continue
        title = (e.findtext("a:title", default="", namespaces=NS) or "").strip()
        link_el = e.find("a:link", NS)
        url = (link_el.attrib.get("href") if link_el is not None else "") or f"https://www.youtube.com/watch?v={vid}"
        published = (e.findtext("a:published", default="", namespaces=NS) or "").strip()
        desc = ""
        group = e.find("media:group", NS)
        if group is not None:
            desc = (group.findtext("media:description", default="", namespaces=NS) or "").strip()
        entries.append({
            "id": vid,
            "title": title,
            "url": url,
            "published": published,
            "description": desc,
        })
    return entries


def is_korean_title(title: str) -> bool:
    """제목에 한글이 충분히 있고 일본어 가나가 없으면 한국어."""
    if not title:
        return False
    if KANA_RE.search(title):
        return False
    hangul = len(HANGUL_RE.findall(title))
    if hangul < MIN_HANGUL_CHARS:
        return False
    letters = hangul + len(LATIN_RE.findall(title))
    # 제목 글자(공백 제외) 중 한글 비중이 충분해야 한국어 영상으로 본다.
    non_space = len(re.sub(r"\s+", "", title))
    if non_space and hangul / non_space < 0.35:
        return False
    if letters and hangul / letters < 0.3:
        return False
    return True


def hits(text: str, keywords: list[str]) -> list[str]:
    low = text.lower()
    return [k for k in keywords if k.lower() in low]


def classify(title: str, description: str) -> dict | None:
    """한국어 연예·스포츠면 {'category': ..., 'score': ...} 아니면 None."""
    if not is_korean_title(title):
        return None
    combined = f"{title}\n{description}"
    # 제외 키워드가 제목이나 설명에 하나라도 걸리면 무조건 제외(보수적).
    if hits(combined, EXCLUDE_KEYWORDS):
        return None

    title_ent = hits(title, ENT_KEYWORDS)
    title_sports = hits(title, SPORTS_KEYWORDS)
    desc_ent = hits(description, ENT_KEYWORDS)
    desc_sports = hits(description, SPORTS_KEYWORDS)

    ent_score = len(title_ent) * 3 + len(desc_ent)
    sports_score = len(title_sports) * 3 + len(desc_sports)

    if ent_score == 0 and sports_score == 0:
        return None  # 애매하면 제외.

    if sports_score > ent_score:
        category = "스포츠"
    elif ent_score > sports_score:
        category = "연예"
    else:
        # 동점이면 제목에 직접 걸린 쪽을 따른다.
        category = "스포츠" if title_sports and not title_ent else "연예"

    return {"category": category, "ent_score": ent_score, "sports_score": sports_score}


def make_summary(description: str, title: str) -> str:
    text = (description or "").strip()
    if not text:
        return title
    text = re.sub(r"\s+", " ", text)
    text = TAG_RE.sub("", text)          # 해시태그 제거
    text = SOURCE_RE.sub("", text)       # '영상 출처: ...' 이하 제거
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return title
    # 첫 1~2문장만
    sentences = re.split(r"(?<=[.!?。！？…])\s+", text)
    summary = " ".join(sentences[:2]).strip()
    if len(summary) > 150:
        summary = summary[:148].rstrip() + "…"
    return summary or title


def normalize_published(published: str) -> str:
    if not published:
        return ""
    try:
        dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return published


def sort_key(v: dict):
    try:
        return datetime.fromisoformat(v.get("published", "").replace("Z", "+00:00"))
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def to_video(entry: dict, category: str) -> dict:
    vid = entry["id"]
    url = entry["url"]
    return {
        "id": vid,
        "title": entry["title"],
        "published": normalize_published(entry["published"]),
        "url": url,
        "embedUrl": f"https://www.youtube-nocookie.com/embed/{vid}",
        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        "isShort": "/shorts/" in url,
        "category": category,
        "summary": make_summary(entry.get("description", ""), entry["title"]),
    }


def load_existing(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # 깨진 파일이면 새로 만든다
        print(f"[warn] 기존 videos.json을 읽지 못했습니다: {exc}", file=sys.stderr)
        return []
    if isinstance(data, dict):
        data = data.get("videos", [])
    if not isinstance(data, list):
        return []
    return [v for v in data if isinstance(v, dict) and v.get("id")]


def main() -> int:
    try:
        xml_bytes = fetch_rss()
    except Exception as exc:
        print(f"[error] RSS를 불러오지 못했습니다: {exc}", file=sys.stderr)
        return 1

    entries = parse_entries(xml_bytes)
    print(f"RSS 영상 {len(entries)}건 수집")

    existing = load_existing(OUT_PATH)
    by_id: dict[str, dict] = {v["id"]: v for v in existing}

    added, kept_existing, excluded = [], [], []
    for e in entries:
        result = classify(e["title"], e["description"])
        if result is None:
            reason = "한국어 아님" if not is_korean_title(e["title"]) else "정치·사회 또는 연예·스포츠 아님"
            excluded.append((e["id"], e["title"], reason))
            if e["id"] in by_id:
                # 이미 들어 있던 연예·스포츠 영상은 유지
                kept_existing.append(e["id"])
            continue
        if e["id"] in by_id and by_id[e["id"]].get("category"):
            # 기존 항목은 유지하되 최신 RSS 내용으로 제목·요약 갱신
            prev = by_id[e["id"]]
            prev.update({
                "title": e["title"],
                "published": normalize_published(e["published"]),
                "url": e["url"],
                "embedUrl": f"https://www.youtube-nocookie.com/embed/{e['id']}",
                "thumbnail": f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg",
                "isShort": "/shorts/" in e["url"],
                "summary": make_summary(e.get("description", ""), e["title"]),
            })
            if not prev.get("category"):
                prev["category"] = result["category"]
            kept_existing.append(e["id"])
        else:
            by_id[e["id"]] = to_video(e, result["category"])
            added.append((e["id"], e["title"], result["category"]))

    merged = sorted(by_id.values(), key=sort_key, reverse=True)[:MAX_ITEMS]

    # 출력 순서도 최신순 유지
    OUT_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\n포함 {len(merged)}건:")
    for v in merged:
        mark = "+" if v["id"] in {a[0] for a in added} else "="
        print(f"  {mark} [{v['category']}] {v['id']} | {v['title']} | {v['published']}")
        print(f"      요약: {v['summary']}")

    print(f"\n제외 {len(excluded)}건:")
    for vid, title, reason in excluded:
        print(f"  - {vid} | {title}  ({reason})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
