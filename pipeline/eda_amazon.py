"""Exploratory data analysis of the evaluation subset, and the train / dev / test split.

    python eda_amazon.py                                   # uses data/amazon/eval_1000_1000
    python eda_amazon.py --eval-dir data/amazon/eval_2000_2000

Reads  <eval-dir>/ratings.csv, raw/*.jsonl, and wikipedia.jsonl / facets.jsonl if they exist
Writes <eval-dir>/eda/      figures (PNG) and eda_summary.md with every number in the report
       <eval-dir>/split.csv user_id -> train / dev / test

The split is by person: everyone is in exactly one group, so the test measures how well the
system works for people it has never seen. Train people teach the learned weights and the
popularity baseline; dev people are used to choose settings; test people give the final numbers.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
import matplotlib.ticker
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent
LIKED = 4.0
FILM, BOOK = "#257de0", "#f47230"   # films blue, books orange in every chart
INK, MUTED, GRID = "#191919", "#666666", "#e5e5e5"
FACETS = ("tone", "themes", "setting", "characters", "story", "audience")

plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": "#bbbbbb", "axes.labelcolor": MUTED, "xtick.color": MUTED,
    "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True, "axes.titlelocation": "left",
    "axes.titlesize": 11, "axes.titlecolor": INK, "legend.frameon": False, "figure.dpi": 150,
})


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()


def save(fig, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--eval-dir", type=Path, default=ROOT / "data" / "amazon" / "eval_1000_1000")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--train", type=float, default=0.6, help="share of people for training")
    parser.add_argument("--dev", type=float, default=0.2, help="share for choosing settings (rest is test)")
    args = parser.parse_args()
    d = args.eval_dir
    out = d / "eda"
    out.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["# Exploratory data analysis\n", f"Data: `{d.name}`\n"]

    # ---------- load ----------
    ratings = []
    with (d / "ratings.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            ratings.append((row["user_id"], row["item_id"], row["domain"], float(row["rating"]), int(row["timestamp"])))
    works: dict[str, dict] = {}
    for name in ("amazon_movies.jsonl", "amazon_books.jsonl"):
        with (d / "raw" / name).open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    item = json.loads(line)
                    works[item["id"]] = item
    people = sorted({r[0] for r in ratings})

    # ---------- 1. size and structure ----------
    n_films = sum(1 for w in works.values() if w["media_type"] == "movie")
    n_books = sum(1 for w in works.values() if w["media_type"] == "book")
    by_domain = Counter(r[2] for r in ratings)
    density = len(ratings) / (len(people) * len(works))
    lines += ["## 1. Size and structure\n",
              "| | Count |", "|---|---|",
              f"| People | {len(people):,} |", f"| Films | {n_films:,} |", f"| Books | {n_books:,} |",
              f"| Ratings of films | {by_domain['movie']:,} |", f"| Ratings of books | {by_domain['book']:,} |",
              f"| Share of all person-work pairs that have a rating | {density:.2%} |", ""]
    lines.append("Most people have rated only a small share of the works: the data is *sparse*, which is "
                 "normal for recommendation data.\n")

    # ---------- 2. class balance: the stars ----------
    stars = {dom: Counter(round(r[3]) for r in ratings if r[2] == dom) for dom in ("movie", "book")}
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    xs = [1, 2, 3, 4, 5]
    for k, (dom, col, label) in enumerate((("movie", FILM, "Films"), ("book", BOOK, "Books"))):
        total = sum(stars[dom].values()) or 1
        vals = [100 * stars[dom][s] / total for s in xs]
        ax.bar([x + (k - 0.5) * 0.38 for x in xs], vals, width=0.36, color=col, label=label)
        for x, v in zip(xs, vals):
            if v >= 4:
                ax.text(x + (k - 0.5) * 0.38, v + 1, f"{v:.0f}%", ha="center", fontsize=8, color=INK)
    ax.set_xticks(xs, [f"{s} star{'s' if s > 1 else ''}" for s in xs])
    ax.set_ylabel("Share of ratings (%)")
    ax.set_title("Ratings are heavily skewed toward 5 stars")
    ax.legend()
    save(fig, out / "fig1_star_ratings.png")
    enjoyed = sum(1 for r in ratings if r[3] >= LIKED) / len(ratings)
    five = sum(1 for r in ratings if r[3] >= 5) / len(ratings)
    lines += ["## 2. Class balance\n",
              f"- {enjoyed:.0%} of ratings are 4-5 stars (\"enjoyed\"), {five:.0%} are 5 stars "
              f"(figure `fig1_star_ratings.png`).",
              "- This is a strong imbalance: low ratings are rare because people mostly review what they "
              "chose and liked. So the task is framed as *ranking* (are the books a person enjoyed near the "
              "top of the list?) rather than predicting star ratings, and books a person never rated are "
              "treated as unknown, not as disliked.\n"]

    # ---------- 3. activity per person ----------
    per_person = defaultdict(lambda: [0, 0, 0, 0])
    for u, _, dom, r, _ in ratings:
        s = per_person[u]
        s[0 if dom == "movie" else 1] += 1
        if r >= LIKED:
            s[2 if dom == "movie" else 3] += 1
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 3.3), sharey=True)
    for ax, idx, col, label in ((axes[0], 2, FILM, "Enjoyed films per person"),
                                (axes[1], 3, BOOK, "Enjoyed books per person")):
        vals = [s[idx] for s in per_person.values()]
        top = max(vals)
        bins = range(0, min(top, 60) + 2)
        ax.hist([min(v, 60) for v in vals], bins=bins, color=col, edgecolor="white", linewidth=0.6)
        ax.set_title(label)
        ax.set_xlabel("Number (60+ grouped at 60)")
    axes[0].set_ylabel("People")
    save(fig, out / "fig2_per_person.png")

    def stats(vals):
        vals = sorted(vals)
        return vals[len(vals) // 2], sum(vals) / len(vals), vals[-1]
    m_med, m_avg, m_max = stats([s[2] for s in per_person.values()])
    b_med, b_avg, b_max = stats([s[3] for s in per_person.values()])
    lines += ["## 3. Activity per person\n",
              "| | Median | Mean | Max |", "|---|---|---|---|",
              f"| Enjoyed films | {m_med} | {m_avg:.1f} | {m_max} |",
              f"| Enjoyed books | {b_med} | {b_avg:.1f} | {b_max} |", "",
              "Figure `fig2_per_person.png`. A few very active people rate far more than the rest (a long "
              "tail). Metrics are averaged per person, so heavy raters don't dominate the results.\n"]

    # ---------- 4. popularity per work ----------
    per_work = Counter(r[1] for r in ratings)
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for mt, col, label in (("movie", FILM, "Films"), ("book", BOOK, "Books")):
        counts = sorted((per_work[w] for w, it in works.items() if it["media_type"] == mt), reverse=True)
        ax.plot(range(1, len(counts) + 1), counts, color=col, linewidth=2, label=label)
    ax.set_yscale("log")
    ax.set_xlabel("Works, most-rated first")
    ax.set_ylabel("Ratings (log scale)")
    ax.set_title("A few works get most of the ratings (long tail)")
    ax.legend()
    save(fig, out / "fig3_per_work.png")
    book_counts = sorted((per_work[w] for w, it in works.items() if it["media_type"] == "book"), reverse=True)
    top10 = sum(book_counts[: max(1, len(book_counts) // 10)]) / max(1, sum(book_counts))
    lines += ["## 4. Popularity per work\n",
              f"- The 10% most-rated books receive {top10:.0%} of all book ratings (figure `fig3_per_work.png`).",
              "- This is why *most popular* is a strong baseline, and it has to be beaten for a "
              "recommender to count as personal.\n"]

    # ---------- 5. missing values ----------
    fields = (("Description", lambda w: len(w.get("synopsis") or "") >= 60),
              ("Director / author", lambda w: bool(w.get("creators"))),
              ("Genres", lambda w: bool(w.get("genres"))),
              ("Year", lambda w: bool(w.get("year"))))
    missing = {}
    for mt in ("movie", "book"):
        group = [w for w in works.values() if w["media_type"] == mt]
        missing[mt] = [100 * sum(1 for w in group if not ok(w)) / max(1, len(group)) for _, ok in fields]
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    ys = range(len(fields))
    for k, (mt, col, label) in enumerate((("movie", FILM, "Films"), ("book", BOOK, "Books"))):
        ax.barh([y + (k - 0.5) * 0.38 for y in ys], missing[mt], height=0.36, color=col, label=label)
        for y, v in zip(ys, missing[mt]):
            ax.text(v + 1, y + (k - 0.5) * 0.38, f"{v:.0f}%", va="center", fontsize=8, color=INK)
    ax.set_yticks(list(ys), [f[0] for f in fields])
    ax.invert_yaxis()
    ax.set_xlabel("Works missing this field (%)")
    ax.set_xlim(0, 110)
    ax.set_title("Missing values in the Amazon metadata")
    ax.legend(loc="upper right")
    save(fig, out / "fig4_missing.png")
    lines += ["## 5. Missing values\n", "| Field | Films missing | Books missing |", "|---|---|---|"]
    lines += [f"| {name} | {missing['movie'][i]:.0f}% | {missing['book'][i]:.0f}% |" for i, (name, _) in enumerate(fields)]
    lines += ["", "Figure `fig4_missing.png`. Years are mostly missing because Amazon lists the DVD or edition, "
              "not the original work; descriptions are missing for some listings. Neither is a problem for "
              "the method, because the facets are written from Wikipedia text, not from these fields. "
              "Works with no usable text at all were already dropped during preparation.\n"]

    # ---------- 6. duplicates ----------
    titles = defaultdict(list)
    for w in works.values():
        titles[(w["media_type"], norm_title(w["title"]))].append(w)
    dups = {k: v for k, v in titles.items() if len(v) > 1}
    lines += ["## 6. Duplicates\n",
              "- Exact duplicate listings (several editions of one work) were merged during preparation; a "
              "person who rated several editions keeps one rating, their highest.",
              f"- {len(dups)} titles still appear more than once "
              f"({sum(1 for k in dups if k[0] == 'movie')} films, {sum(1 for k in dups if k[0] == 'book')} books). "
              "Most are genuinely different works with the same title (remakes such as *Total Recall*, or "
              "different novels called *The Stranger*), which are correctly kept apart.\n"]
    if dups:
        lines += ["| Type | Title | Listed creators |", "|---|---|---|"]
        for (mt, _), v in sorted(dups.items())[:25]:
            creators = "; ".join(((w.get("creators") or ["(none)"])[0]) for w in v)
            lines.append(f"| {'Film' if mt == 'movie' else 'Book'} | {v[0]['title']} | {creators} |")
        lines.append("")

    # ---------- 7. time ----------
    years = Counter(datetime.fromtimestamp(r[4] / 1000, tz=timezone.utc).year for r in ratings)
    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    ys_ = sorted(years)
    ax.bar(ys_, [years[y] for y in ys_], color=MUTED, width=0.8)
    ax.set_title("When the ratings were written")
    ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
    ax.set_ylabel("Ratings")
    save(fig, out / "fig5_years.png")
    lines += ["## 7. Time span\n",
              f"Ratings were written between {ys_[0]} and {ys_[-1]} (figure `fig5_years.png`).\n"]

    # ---------- 8. text coverage (if the later steps have run) ----------
    wiki_path, facets_path = d / "wikipedia.jsonl", d / "facets.jsonl"
    if wiki_path.exists():
        wiki = {}
        with wiki_path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    wiki[row["id"]] = row
        cov = {mt: Counter() for mt in ("movie", "book")}
        for w in works.values():
            row = wiki.get(w["id"]) or {}
            kind = "plot" if row.get("plot") else ("intro" if row.get("article") else "none")
            cov[w["media_type"]][kind] += 1
        fig, ax = plt.subplots(figsize=(6.4, 2.8))
        for y, (mt, label) in enumerate((("movie", "Films"), ("book", "Books"))):
            total = sum(cov[mt].values()) or 1
            left = 0
            for kind, shade, name in (("plot", "#257de0" if mt == "movie" else "#f47230", "Plot section"),
                                      ("intro", "#9cc4ef" if mt == "movie" else "#f9b994", "Opening only"),
                                      ("none", "#dddddd", "No article")):
                share = 100 * cov[mt][kind] / total
                ax.barh(y, share, left=left, color=shade, edgecolor="white", linewidth=2,
                        label=name if mt == "movie" else None)
                if share >= 6:
                    ax.text(left + share / 2, y, f"{name}\n{share:.0f}%", ha="center", va="center", fontsize=7.5,
                            color="white" if kind == "plot" else INK)
                left += share
        ax.set_yticks([0, 1], ["Films", "Books"])
        ax.set_xlim(0, 100)
        ax.set_xlabel("Share of works (%)")
        ax.set_title("Wikipedia text available for the facets")
        save(fig, out / "fig6_wikipedia.png")
        lines += ["## 8. Wikipedia coverage\n", "| | Plot section | Opening only | No article |", "|---|---|---|---|"]
        for mt, label in (("movie", "Films"), ("book", "Books")):
            total = sum(cov[mt].values()) or 1
            lines.append(f"| {label} | {cov[mt]['plot'] / total:.0%} | {cov[mt]['intro'] / total:.0%} | "
                         f"{cov[mt]['none'] / total:.0%} |")
        lines.append("\nFigure `fig6_wikipedia.png`. Works without an article fall back to their Amazon "
                     "description.\n")
    if facets_path.exists():
        facets = {}
        with facets_path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    facets[row["id"]] = row.get("facets") or {}
        have = sum(1 for w in works if w in facets)
        lines += ["## 9. Facet coverage\n", f"- {have:,} of {len(works):,} works have facets.",
                  "| Facet | Works with a value |", "|---|---|"]
        for fct in FACETS:
            k = sum(1 for w in works if (facets.get(w) or {}).get(fct))
            lines.append(f"| {fct} | {k / len(works):.0%} |")
        lines.append("")

    # ---------- split ----------
    rng = random.Random(args.seed)
    order = people[:]
    rng.shuffle(order)
    n_train = round(len(order) * args.train)
    n_dev = round(len(order) * args.dev)
    groups = {u: "train" for u in order[:n_train]}
    groups.update({u: "dev" for u in order[n_train:n_train + n_dev]})
    groups.update({u: "test" for u in order[n_train + n_dev:]})
    with (d / "split.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["user_id", "split"])
        writer.writerows(sorted(groups.items()))
    counts = Counter(groups.values())
    lines += ["## Evaluation protocol: split by person\n",
              f"People are shuffled (seed {args.seed}) and divided into **train {counts['train']:,}**, "
              f"**dev {counts['dev']:,}** and **test {counts['test']:,}** "
              f"({args.train:.0%} / {args.dev:.0%} / {1 - args.train - args.dev:.0%}).",
              "",
              "- *Train*: the learned facet weights and the popularity baseline learn only from these people.",
              "- *Dev*: used to choose settings (the pooling temperature). Never used for final numbers.",
              "- *Test*: final results. For each test person the model sees only the films they rated; the "
              "books they enjoyed are hidden and must be found among all candidate books.",
              "- Splitting by person (rather than by rating) means every test person is completely new to the "
              "system, which matches how the app is used: a new person picks favorites and gets books.\n"]

    (out / "eda_summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"\nWrote {out} and {d / 'split.csv'}")


if __name__ == "__main__":
    main()
