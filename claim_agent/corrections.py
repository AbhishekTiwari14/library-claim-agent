import re

from .models import FrameBookBox

CLARIFY = "Which book should I exclude? Say exclude book number, followed by its number on the screen."
NUMBER_WORDS = (
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
)


def parse_utterance(text: str) -> str | int | None:
    words = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    if words in {"confirm exclusion", "confirm the exclusion", "yes confirm exclusion"}:
        return "confirm"
    if words in {"cancel exclusion", "cancel the exclusion"}:
        return "cancel"
    direction = re.fullmatch(
        r"(?:please )?exclude (?:the )?book on (?:the )?(left|right)(?: please)?", words
    )
    if direction:
        return direction[1]
    ordinal = re.fullmatch(
        r"(?:please )?exclude (?:the )?book (?:number )?(\d{1,2}|"
        + "|".join(NUMBER_WORDS)
        + r")(?: please)?",
        words,
    )
    if ordinal:
        return (
            int(ordinal[1])
            if ordinal[1].isdigit()
            else NUMBER_WORDS.index(ordinal[1]) + 1
        )
    if words in {"exclude book", "exclude the book", "exclude this book"}:
        return "unclear"
    return None


def target_book(
    analysis: dict | None, choice: str | int, excluded: list[FrameBookBox]
) -> tuple[int, FrameBookBox] | None:
    if not analysis:
        return None
    frame = analysis["frame"]
    candidates = sorted(
        (tuple(row["bbox_xyxy"]) for row in analysis["books"]),
        key=lambda box: (box[0] + box[2], box[1], box[0], box[2], box[3]),
    )
    standing = [
        (number, FrameBookBox(frame_ref=frame["frame_ref"], bbox_xyxy=box))
        for number, box in enumerate(candidates, 1)
    ]
    hidden = analysis.get("excluded_books", [])
    standing = [
        (number, box)
        for number, box in standing
        if box not in excluded and box.bbox_xyxy not in hidden
    ]
    if isinstance(choice, int):
        return next((row for row in standing if row[0] == choice), None)
    if choice not in {"left", "right"} or not standing:
        return None
    if choice == "right":
        standing.reverse()
    if len(standing) > 1:
        first, second = (row[1].bbox_xyxy for row in standing[:2])
        if abs(first[0] + first[2] - second[0] - second[2]) < 0.10 * frame["width_px"]:
            return None
    return standing[0]
