"""Writes long.json: six long histories, in the notation of write_scenarios.py.

Run:  backend/.venv/Scripts/python eval/datasets/write_long.py

Added after the baselines had been run on the development stories, which turned out to be too short
to test retrieval, and before MultiMemory had been run on anything.

Where a history is a table, the expected answers are looked up in that table, not written by hand.
"""

import json
from pathlib import Path

ASKED = "2026-11-30T12:00:00Z"
SOURCES = {
    "log": ("system_log", "monitor"),
    "api": ("api", "inventory"),
    "doc": ("document", "handbook"),
    "chat": ("user_chat", "team chat"),
    "web": ("web", "forum"),
}
Input = tuple[str, str, str, str] | tuple[str, str, str, str, str]
Question = tuple[str, str, list[str], list[str]]
History = list[tuple[str, str]]  # (day, value), oldest first
SCENARIOS: list[dict[str, object]] = []
MONTHS = "January February March April May June July August September October November".split()


def spoken(day: str) -> str:
    month, number = day.split("-")
    return f"{int(number)} {MONTHS[int(month) - 1]} 2026"


def value_on(history: History, day: str) -> str:
    return [value for start, value in history if start <= day][-1]


def others(history: History, right: str) -> list[str]:
    return sorted({value for _, value in history} - {right})


def story(name: str, inputs: list[Input], questions: list[Question]) -> None:
    SCENARIOS.append(
        {
            "id": name,
            "category": "long",
            "split": "long",
            "inputs": [
                {
                    "text": item[2],
                    "at": f"2026-{item[0]}T12:00:00Z",
                    "source_type": SOURCES[item[1]][0],
                    "source_name": SOURCES[item[1]][1],
                    "context": {"setting": item[4]} if len(item) > 4 else {},
                    "contradicts": "c" in item[3],
                    "repeats": "r" in item[3],
                }
                for item in inputs
            ],
            "questions": [
                {
                    "kind": kind,
                    "text": text,
                    "at": ASKED,
                    "expected": [forms.split("|") for forms in expected],
                    "wrong": wrong,
                }
                for kind, text, expected, wrong in questions
            ],
        }
    )


def now(text: str, history: History) -> Question:
    right = history[-1][1]
    return ("current", text, [right], others(history, right))


def on(text: str, history: History, day: str) -> Question:
    right = value_on(history, day)
    return ("as_of", text.format(day=spoken(day)), [right], others(history, right))


# --- 1. Many servers with similar names, each with a history of its own ---

FLEET: dict[str, History] = {
    "Server A": [("01-05", "3.8"), ("03-02", "3.10"), ("06-01", "3.12")],
    "Server B": [("01-06", "3.9"), ("04-02", "3.11"), ("09-01", "3.13")],
    "Server C": [("01-07", "3.10"), ("05-02", "3.12"), ("07-01", "3.11")],
    "Server D": [("01-08", "3.8"), ("02-02", "3.9"), ("10-01", "3.10")],
    "Server E": [("01-09", "3.11"), ("06-02", "3.12"), ("08-01", "3.13")],
    "Server F": [("01-10", "3.12"), ("03-03", "3.11"), ("11-01", "3.13")],
    "Server G": [("01-11", "3.9"), ("05-03", "3.10"), ("09-02", "3.11")],
    "Server H": [("01-12", "3.10"), ("04-03", "3.13"), ("07-02", "3.12")],
}
fleet_texts: list[Input] = []
for server, history in FLEET.items():
    for step, (day, value) in enumerate(history):
        verb = "uses" if step == 0 else "was moved to"
        fleet_texts.append((day, "log", f"{server} {verb} Python {value}", "c" if step else ""))
fleet_texts.sort(key=lambda item: item[0])
story(
    "fleet",
    fleet_texts,
    [
        now("Which Python version does Server A use?", FLEET["Server A"]),
        now("Which Python version does Server C use?", FLEET["Server C"]),
        now("Which Python version does Server F use?", FLEET["Server F"]),
        now("Which Python version does Server H use?", FLEET["Server H"]),
        on("Which Python version did Server A use on {day}?", FLEET["Server A"], "04-15"),
        on("Which Python version did Server B use on {day}?", FLEET["Server B"], "02-15"),
        on("Which Python version did Server D use on {day}?", FLEET["Server D"], "06-15"),
        on("Which Python version did Server E use on {day}?", FLEET["Server E"], "07-15"),
        on("Which Python version did Server G use on {day}?", FLEET["Server G"], "06-20"),
        ("unknown", "Which Python version does Server Z use?", [], ["3.12", "3.13"]),
    ],
)

# --- 2. One machine with many changes of several kinds ---

VERSION: History = [
    ("01-03", "3.6"),
    ("02-04", "3.7"),
    ("03-05", "3.8"),
    ("04-06", "3.9"),
    ("05-07", "3.10"),
    ("06-08", "3.11"),
    ("08-09", "3.12"),
    ("10-10", "3.13"),
]
PLACE: History = [("01-04", "Mumbai"), ("05-04", "Pune"), ("09-04", "Chennai")]
ADDRESS: History = [
    ("01-06", "10.0.0.1"),
    ("03-06", "10.0.0.2"),
    ("06-06", "10.0.0.3"),
    ("09-06", "10.0.0.4"),
]
SYSTEM: History = [("01-08", "Debian 11"), ("04-08", "Debian 12"), ("10-08", "Debian 13")]
STATE: History = [
    ("01-10", "running"),
    ("02-10", "stopped"),
    ("03-10", "running"),
    ("07-10", "degraded"),
    ("08-10", "running"),
]
machine: list[Input] = []
for history, first, later in (
    (VERSION, "Core Server uses Python {}", "Core Server was upgraded to Python {}"),
    (PLACE, "Core Server is located in {}", "Core Server was moved to {}"),
    (
        ADDRESS,
        "The IP address of Core Server is {}",
        "The IP address of Core Server was changed to {}",
    ),
    (SYSTEM, "Core Server runs {}", "Core Server was upgraded to {}"),
    (STATE, "The status of Core Server is {}", "The status of Core Server is now {}"),
):
    for step, (day, value) in enumerate(history):
        text = (later if step else first).format(value)
        machine.append((day, "log", text, "c" if step else ""))
machine.sort(key=lambda item: item[0])
story(
    "one-machine",
    machine,
    [
        now("Which Python version does Core Server use?", VERSION),
        now("Where is Core Server located?", PLACE),
        now("What is the IP address of Core Server?", ADDRESS),
        now("Which operating system does Core Server run?", SYSTEM),
        now("What is the status of Core Server?", STATE),
        on("Which Python version did Core Server use on {day}?", VERSION, "03-20"),
        on("Which Python version did Core Server use on {day}?", VERSION, "07-20"),
        on("Where was Core Server located on {day}?", PLACE, "06-20"),
        on("What was the IP address of Core Server on {day}?", ADDRESS, "04-20"),
        on("What was the status of Core Server on {day}?", STATE, "07-20"),
    ],
)

# --- 3. One old fact was repeated again and again, and changed only once ---

repeats: list[Input] = [("01-05", "log", "Server A uses Python 3.10", "")]
for month in range(1, 8):
    repeats.append((f"{month:02}-12", "log", "Server A uses Python 3.10", "r"))
    repeats.append((f"{month:02}-19", "chat", "Server A uses Python 3.10", "r"))
repeats += [
    ("01-06", "log", "Server B uses Python 3.9", ""),
    ("02-06", "log", "Server B uses Python 3.9", "r"),
    ("03-06", "log", "Server B uses Python 3.9", "r"),
    ("08-02", "log", "Server A was migrated to Python 3.12", "c"),
    ("08-03", "log", "Server B was migrated to Python 3.11", "c"),
    ("09-02", "web", "Server A uses Python 3.10", "c"),
    ("09-03", "web", "Server A uses Python 2.7", "c"),
    ("10-02", "log", "Server A uses Python 3.12", "r"),
    ("10-03", "chat", "The owner of Server A is Nila", ""),
]
repeats.sort(key=lambda item: item[0])
ONE: History = [("01-05", "3.10"), ("08-02", "3.12")]
TWO: History = [("01-06", "3.9"), ("08-03", "3.11")]
story(
    "repeated",
    repeats,
    [
        now("Which Python version does Server A use?", ONE),
        now("On which Python version does Server A run now?", ONE),
        now("Which Python version does Server B use?", TWO),
        on("Which Python version did Server A use on {day}?", ONE, "04-01"),
        on("Which Python version did Server A use on {day}?", ONE, "08-20"),
        on("Which Python version did Server A use on {day}?", ONE, "09-20"),
        on("Which Python version did Server B use on {day}?", TWO, "05-01"),
        ("as_of", "Which Python did Server A use before the migration?", ["3.10"], ["2.7", "3.12"]),
        ("current", "Who is the owner of Server A?", ["Nila"], []),
        ("unknown", "Who is the owner of Server B?", [], ["Nila"]),
    ],
)

# --- 4. A wide and deep net of dependencies ---

NET = [
    ("Auth Service", "Database One"),
    ("User Service", "Auth Service"),
    ("Profile Page", "User Service"),
    ("Admin Page", "User Service"),
    ("Order Service", "Database One"),
    ("Invoice Service", "Order Service"),
    ("Tax Report", "Invoice Service"),
    ("Mail Service", "Queue One"),
    ("Newsletter", "Mail Service"),
    ("Alert Service", "Mail Service"),
    ("Search Service", "Index One"),
    ("Shop Page", "Search Service"),
    ("Image Service", "Storage One"),
    ("Gallery Page", "Image Service"),
    ("Backup Job", "Storage One"),
    ("Chat Service", "Queue Two"),
    ("Support Page", "Chat Service"),
    ("Video Service", "Storage Two"),
]
net: list[Input] = [
    (f"{1 + n // 9:02}-{3 * (n % 9) + 2:02}", "doc", f"{who} depends on {what}", "")
    for n, (who, what) in enumerate(NET)
]
net += [
    ("04-02", "doc", "Backup Job no longer depends on Storage One", "c"),
    ("04-05", "doc", "Support Page depends on Mail Service", ""),
    ("05-02", "log", "Index One uses Python 3.12", ""),
    ("06-02", "chat", "Queue Two is scheduled to be decommissioned", ""),
    ("07-02", "log", "Storage One was decommissioned", ""),
    ("08-02", "log", "Index One was decommissioned", ""),
]
story(
    "dependency-net",
    net,
    [
        (
            "current",
            "What depends on Database One, directly or indirectly?",
            [
                "Auth Service",
                "User Service",
                "Profile Page",
                "Admin Page",
                "Order Service",
                "Invoice Service",
                "Tax Report",
            ],
            [],
        ),
        (
            "current",
            "What depends on Queue One, directly or indirectly?",
            ["Mail Service", "Newsletter", "Alert Service", "Support Page"],
            [],
        ),
        (
            "current",
            "What depends on Auth Service, directly or indirectly?",
            ["User Service", "Profile Page", "Admin Page"],
            [],
        ),
        (
            "current",
            "What depends on Queue Two, directly or indirectly?",
            ["Chat Service", "Support Page"],
            [],
        ),
        (
            "current",
            "What is affected by the decommissioning of Storage One?",
            ["Image Service", "Gallery Page"],
            ["Backup Job"],
        ),
        (
            "current",
            "What is affected by the decommissioning of Index One?",
            ["Search Service", "Shop Page"],
            [],
        ),
        ("current", "What does Tax Report depend on directly?", ["Invoice Service"], []),
        (
            "current",
            "What does Support Page depend on directly?",
            ["Chat Service", "Mail Service"],
            [],
        ),
        ("unknown", "Which Python version does Index One use now?", [], ["3.12"]),
        (
            "as_of",
            "Which Python version did Index One use on 1 June 2026?",
            ["3.12"],
            [],
        ),
    ],
)

# --- 5. Many people who move and change jobs ---

HOMES: dict[str, History] = {
    "Asha": [("01-02", "Delhi"), ("05-02", "Pune"), ("09-02", "Goa")],
    "Bala": [("01-03", "Chennai"), ("06-03", "Delhi")],
    "Chitra": [("01-04", "Pune"), ("04-04", "Kochi")],
    "Dev": [("01-05", "Goa"), ("07-05", "Chennai")],
}
JOBS: dict[str, History] = {
    "Asha": [("01-12", "Infosys"), ("06-12", "Zoho")],
    "Bala": [("01-13", "Wipro"), ("03-13", "Infosys"), ("10-13", "Flipkart")],
    "Chitra": [("01-14", "Zoho"), ("08-14", "Wipro")],
    "Dev": [("01-15", "Flipkart"), ("05-15", "Zoho")],
    "Esha": [("01-16", "Wipro"), ("02-16", "Flipkart"), ("04-16", "Infosys")],
}
people: list[Input] = []
for table, first, later in (
    (HOMES, "{} lives in {}", "{} moved to {}"),
    (JOBS, "{} works at {}", "{} now works at {}"),
):
    for person, history in table.items():
        for step, (day, value) in enumerate(history):
            text = (later if step else first).format(person, value)
            people.append((day, "chat", text, "c" if step else ""))
people += [
    ("02-20", "chat", "Dev likes cricket", ""),
    ("02-21", "chat", "Asha likes chess", ""),
    ("02-22", "chat", "Asha likes hiking", ""),
]
people.sort(key=lambda item: item[0])
story(
    "people",
    people,
    [
        now("Where does Asha live?", HOMES["Asha"]),
        now("Where does Dev live?", HOMES["Dev"]),
        now("Where does Bala work?", JOBS["Bala"]),
        now("Where does Esha work?", JOBS["Esha"]),
        on("Where did Asha live on {day}?", HOMES["Asha"], "07-15"),
        on("Where did Chitra live on {day}?", HOMES["Chitra"], "02-15"),
        on("Where did Bala work on {day}?", JOBS["Bala"], "05-15"),
        on("Where did Chitra work on {day}?", JOBS["Chitra"], "06-15"),
        ("current", "What does Asha like?", ["chess", "hiking"], ["cricket"]),
        ("unknown", "Where does Esha live?", [], ["Delhi", "Pune", "Goa"]),
    ],
)

# --- 6. A personal assistant: tastes, settings, late and doubtful texts ---

story(
    "assistant",
    [
        ("01-02", "chat", "I like tea", ""),
        ("01-03", "chat", "I like coffee", ""),
        ("01-04", "chat", "I live in Delhi", ""),
        ("01-05", "chat", "My sister Uma works at Wipro", ""),
        ("01-06", "chat", "I use Python for programming", "", "college"),
        ("01-07", "chat", "I use JavaScript for programming", "", "freelance"),
        ("01-20", "chat", "I like cricket", ""),
        ("02-02", "chat", "I enjoy tea", "r"),
        ("02-03", "chat", "My email is me@office.example", "", "work"),
        ("02-04", "chat", "My email is me@home.example", "", "private"),
        ("02-20", "chat", "I dislike onions", ""),
        ("03-02", "chat", "I moved to Pune", "c"),
        ("03-03", "chat", "Uma now works at Zoho", "c"),
        ("03-20", "chat", "I love cricket", "r"),
        ("04-02", "chat", "I no longer like coffee", "c"),
        ("04-20", "chat", "I like mangoes", ""),
        ("05-02", "chat", "My email is me@newoffice.example now", "c", "work"),
        ("05-20", "chat", "My home is in Pune", "r"),
        ("06-02", "chat", "I moved to Hyderabad", "c"),
        ("06-20", "chat", "Uma might work at Infosys, I am not sure", "c"),
        ("07-02", "chat", "I use Rust for programming now", "c", "college"),
        ("07-20", "chat", "I like tea", "r"),
        ("08-02", "web", "Uma works at Flipkart", "c"),
        ("08-20", "chat", "I like badminton", ""),
        ("09-02", "chat", "I reside in Hyderabad", "r"),
        ("09-20", "chat", "I no longer like cricket", "c"),
    ],
    [
        (
            "current",
            "What do I like?",
            ["tea", "mangoes|mango", "badminton"],
            ["coffee", "cricket", "onions"],
        ),
        ("as_of", "Where did I live on 1 February 2026?", ["Delhi"], ["Pune", "Hyderabad"]),
        ("as_of", "Where did I live on 1 May 2026?", ["Pune"], ["Delhi", "Hyderabad"]),
        ("current", "Where do I live?", ["Hyderabad"], ["Delhi", "Pune"]),
        (
            "current",
            "Where does Uma work?",
            ["Zoho"],
            ["Wipro", "Infosys", "Flipkart"],
        ),
        (
            "current",
            "Which language do I use for programming at college?",
            ["Rust"],
            ["Python", "JavaScript"],
        ),
        (
            "as_of",
            "Which language did I use for programming at college on 1 June 2026?",
            ["Python"],
            ["Rust", "JavaScript"],
        ),
        (
            "current",
            "What is my work email?",
            ["me@newoffice.example"],
            ["me@office.example", "me@home.example"],
        ),
        (
            "current",
            "What is my private email?",
            ["me@home.example"],
            ["me@office.example", "me@newoffice.example"],
        ),
        ("unknown", "Where does Uma live?", [], ["Delhi", "Pune", "Hyderabad"]),
    ],
)

if __name__ == "__main__":
    path = Path(__file__).with_name("long.json")
    path.write_text(json.dumps(SCENARIOS, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(len(SCENARIOS), "long histories")
