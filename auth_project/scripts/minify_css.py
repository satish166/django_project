"""Safe, zero-dependency CSS minifier that generates .min.css next to source stylesheets."""

import gzip
from pathlib import Path
import re

CSS_DIR = Path(__file__).resolve().parent.parent / "static" / "css"
FILES = ["auth.css", "plp.css", "visual_search.css", "n8n_chat_widget.css"]

TOKEN_RE = re.compile(
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*[\s\S]*?\*/|url\((?:\\.|[^)])*\))',
    re.MULTILINE,
)


def minify_css(source):
    # Preserve quoted strings and url(...) while removing comments
    tokens = []

    def _stash(match):
        text = match.group(0)
        if text.startswith("/*"):
            return ""
        idx = len(tokens)
        tokens.append(text)
        return f"__CSS_TOK_{idx}__"

    stripped = TOKEN_RE.sub(_stash, source)
    # Collapse whitespace runs into a single space
    stripped = re.sub(r"\s+", " ", stripped)
    # Trim spaces around structural punctuation (keeps space BEFORE ':' so '.a :hover' stays distinct from '.a:hover')
    stripped = re.sub(r"\s*([{};,>~])\s*", r"\1", stripped)
    stripped = re.sub(r":\s+", ":", stripped)
    # Preserve spaces around logical keywords inside @media / @supports
    stripped = re.sub(r"\b(and|or|not)\(", r"\1 (", stripped)
    # Remove redundant trailing semicolons before '}'
    stripped = re.sub(r";}", "}", stripped)
    stripped = stripped.strip()

    for idx, text in enumerate(tokens):
        stripped = stripped.replace(f"__CSS_TOK_{idx}__", text)
    return stripped


def main():
    total_raw = 0
    total_min = 0
    for name in FILES:
        src_path = CSS_DIR / name
        min_name = name.replace(".css", ".min.css")
        out_path = CSS_DIR / min_name
        raw = src_path.read_text(encoding="utf-8")
        minified = minify_css(raw)
        out_path.write_text(minified, encoding="utf-8")

        raw_bytes = len(raw.encode("utf-8"))
        min_bytes = len(minified.encode("utf-8"))
        raw_gz = len(gzip.compress(raw.encode("utf-8")))
        min_gz = len(gzip.compress(minified.encode("utf-8")))
        pct = ((raw_bytes - min_bytes) / raw_bytes * 100) if raw_bytes else 0.0
        total_raw += raw_bytes
        total_min += min_bytes
        print(
            f"{name} -> {min_name}: {raw_bytes:,}B -> {min_bytes:,}B "
            f"(-{pct:.1f}%) | gzip: {raw_gz:,}B -> {min_gz:,}B"
        )
    total_pct = ((total_raw - total_min) / total_raw * 100) if total_raw else 0.0
    print(f"TOTAL: {total_raw:,}B -> {total_min:,}B (-{total_pct:.1f}%)")


if __name__ == "__main__":
    main()
