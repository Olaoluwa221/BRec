"""Runs every model and experiment on the evaluation subset and writes the results for the report.

    python evaluate.py                                     # uses data/amazon/eval_1000_1000
    python evaluate.py --eval-dir data/amazon/eval_2000_2000

Needs (from the earlier steps, all in <eval-dir>):
    EvalCatalog.json  vectors from build_catalog.py      ratings.csv  from make_eval_subset.py
    split.csv         from eda_amazon.py
Writes <eval-dir>/results/:
    results.md        every table, ready to copy into the report
    metrics.csv       every condition, every metric, with 95% confidence intervals
    examples.md       real test people: their films, the recommended books, which ones they enjoyed
    fig_*.png         the charts

The task, for every model: a test person's films go in (rated 4-5 = liked, 1-2 = disliked); all
candidate books are ranked; we check where the books they enjoyed (rated 4-5, never shown to the
model) land. Metrics are per person, then averaged: Hit@10, Recall@10, NDCG@10.

Models
    Most popular             books most enjoyed by *train* people first, the same list for everyone
                             (a sanity check: any personal recommender should beat it)
    Collaborative filtering  "people who enjoyed these films also enjoyed these books": item-to-item
       (BASELINE)            similarity learned from which train people enjoyed which films and books.
                             Uses behavior only; knows nothing about the stories.
    Hand-weighted            the app's scoring exactly: facet weights set by hand, soft-max pooling
    Learned weights  (MAIN)  same plot-similarity features, but how much each one counts is *learned*
                             from train people with logistic regression (the trainable component).
                             Uses meaning only; no other people's ratings at prediction time.
    Learned + CF             the main approach plus the collaborative-filtering score as one more
                             learned feature (does plot similarity add to behavior?)
Experiments (each changes one thing about the main approach and retrains it)
    E1 components            overall vector only / facets only / plot facets only / no plot facets / no dislikes
    E2 training data size    main approach and baseline trained on 10%, 25%, 50%, 100% of train people
    E3 temperature           pooling temperature 0.01 ... 1 and plain averaging; chosen on dev people
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent
LIKED, DISLIKED = 4.0, 2.0
K = 10                                    # we score the top 10, like the app's For You list
COMPONENTS = ["overall", "tone", "themes", "setting", "characters", "story", "audience"]
HAND_WEIGHTS = {"overall": 0.20, "themes": 0.25, "tone": 0.20, "story": 0.10, "characters": 0.10,
                "setting": 0.08, "audience": 0.07}         # the app's weights (Recommender.swift)
APP_TEMPERATURE, APP_DISLIKE_PENALTY = 0.1, 0.5
PLOT = ["themes", "characters", "story"]                   # facets that describe the plot itself
TEMPERATURES: list[float | None] = [0.01, 0.03, 0.1, 0.3, 1.0, None]   # None = plain average
NEGATIVES_PER_POSITIVE = 10
BOOTSTRAP = 2000

MAIN, REF = "#257de0", "#9aa0a6"
INK, MUTED, GRID = "#191919", "#666666", "#e5e5e5"
plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": "#bbbbbb", "axes.labelcolor": MUTED, "xtick.color": MUTED,
    "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True, "axes.titlelocation": "left",
    "axes.titlesize": 11, "axes.titlecolor": INK, "legend.frameon": False,
})


# ---------------------------------------------------------------- data

def decode(value) -> np.ndarray:
    if isinstance(value, str):
        v = np.frombuffer(base64.b64decode(value), dtype=np.int8).astype(np.float32) / 127.0
    else:
        v = np.asarray(value, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


class Data:
    """Similarity between every film and every book, per component, plus everyone's ratings."""

    def __init__(self, eval_dir: Path) -> None:
        catalog = json.loads((eval_dir / "EvalCatalog.json").read_text(encoding="utf-8"))
        films = [e for e in catalog if e["mediaType"] == "movie"]
        books = [e for e in catalog if e["mediaType"] == "book"]
        self.film_ids = [e["id"] for e in films]
        self.book_ids = [e["id"] for e in books]
        self.title = {e["id"]: e["title"] for e in catalog}
        self.f_index = {w: i for i, w in enumerate(self.film_ids)}
        self.b_index = {w: i for i, w in enumerate(self.book_ids)}
        self.sim: dict[str, np.ndarray] = {}
        self.both: dict[str, np.ndarray] = {}   # True where film and book both have this component
        self.coverage: dict[str, float] = {}
        for c in COMPONENTS:
            fv, fm = self._matrix(films, c)
            bv, bm = self._matrix(books, c)
            self.sim[c] = (fv @ bv.T).astype(np.float32)
            self.both[c] = fm[:, None] & bm[None, :]
            self.coverage[c] = (fm.sum() + bm.sum()) / (len(films) + len(books))
        num = sum(HAND_WEIGHTS[c] * self.sim[c] * self.both[c] for c in COMPONENTS)
        den = sum(HAND_WEIGHTS[c] * self.both[c] for c in COMPONENTS)
        self.hand = (num / np.maximum(den, 1e-9)).astype(np.float32)

        split = {}
        with (eval_dir / "split.csv").open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                split[row["user_id"]] = row["split"]
        liked, disliked, enjoyed, rated = (defaultdict(list) for _ in range(4))
        with (eval_dir / "ratings.csv").open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                u, w, r = row["user_id"], row["item_id"], float(row["rating"])
                if row["domain"] == "movie" and w in self.f_index:
                    if r >= LIKED:
                        liked[u].append(self.f_index[w])
                    elif r <= DISLIKED:
                        disliked[u].append(self.f_index[w])
                elif row["domain"] == "book" and w in self.b_index:
                    rated[u].append((self.b_index[w], r))
                    if r >= LIKED:
                        enjoyed[u].append(self.b_index[w])
        self.people: dict[str, list[str]] = {"train": [], "dev": [], "test": []}

        self.person: dict[str, dict] = {}
        for u, group in sorted(split.items()):
            if liked.get(u) and enjoyed.get(u):
                self.people[group].append(u)
                self.person[u] = {"liked": np.array(liked[u]), "disliked": np.array(disliked.get(u, []), dtype=int),
                                  "enjoyed": np.array(enjoyed[u]), "rated": rated[u]}
        self.set_behavior(self.people["train"])

    def set_behavior(self, people: list[str]) -> None:
        """What the behavior-based models learn from: which of these people enjoyed which films and books.
        co[f, b] = people who enjoyed both film f and book b; cf = co / sqrt(film fans * book fans), the
        cosine similarity used by item-to-item collaborative filtering."""
        films = np.zeros((len(people), len(self.film_ids)), dtype=np.float32)
        books = np.zeros((len(people), len(self.book_ids)), dtype=np.float32)
        for i, u in enumerate(people):
            films[i, self.person[u]["liked"]] = 1
            books[i, self.person[u]["enjoyed"]] = 1
        self.co = films.T @ books
        self.film_fans = films.sum(axis=0)
        self.popularity = books.sum(axis=0)
        den = np.sqrt(np.outer(self.film_fans, self.popularity))
        self.cf = np.divide(self.co, den, out=np.zeros_like(self.co), where=den > 0)

    @staticmethod
    def _matrix(entries: list[dict], component: str) -> tuple[np.ndarray, np.ndarray]:
        vectors, present = [], []
        for e in entries:
            raw = e.get("embedding") if component == "overall" else (e.get("facets") or {}).get(component)
            vectors.append(decode(raw) if raw is not None else None)
            present.append(raw is not None)
        dim = next((len(v) for v in vectors if v is not None), 1)
        out = np.zeros((len(entries), dim), dtype=np.float32)
        for i, v in enumerate(vectors):
            if v is not None:
                out[i] = v
        return out, np.array(present)


# ---------------------------------------------------------------- scoring

def pool(rows: np.ndarray, temperature: float | None) -> np.ndarray:
    """Multi-interest pooling over a person's liked films (rows: films x books), as in the app:
    a soft maximum (log-sum-exp); None = plain average."""
    if temperature is None:
        return rows.mean(axis=0)
    best = rows.max(axis=0)
    return best + temperature * np.log(np.exp((rows - best) / temperature).mean(axis=0))


def features(data: Data, u: str, temperature: float | None) -> np.ndarray:
    """Per book: pooled similarity for each component (7 columns), then the similarity to the closest
    disliked film for each component (7 columns, 0 when there are none), then the collaborative-
    filtering score (1 column, used only by the + CF variant). Shape: books x 15."""
    p = data.person[u]
    cols = [pool(data.sim[c][p["liked"]], temperature) for c in COMPONENTS]
    if len(p["disliked"]):
        cols += [np.maximum(data.sim[c][p["disliked"]].max(axis=0), 0) for c in COMPONENTS]
    else:
        cols += [np.zeros(len(data.book_ids), dtype=np.float32)] * len(COMPONENTS)
    cols.append(data.cf[p["liked"]].mean(axis=0))
    return np.stack(cols, axis=1)


def cf_scores(data: Data, u: str) -> np.ndarray:
    """Item-to-item collaborative filtering: a book's total similarity to the films the person liked."""
    return data.cf[data.person[u]["liked"]].sum(axis=0)


CF_COLUMN = 2 * len(COMPONENTS)


def columns(components: list[str], dislikes: bool = True, cf: bool = False) -> list[int]:
    idx = [COMPONENTS.index(c) for c in components]
    return idx + ([len(COMPONENTS) + i for i in idx] if dislikes else []) + ([CF_COLUMN] if cf else [])


def hand_scores(data: Data, u: str) -> np.ndarray:
    """The app's Recommender, exactly: hand weights, soft max at T = 0.1, dislike penalty 0.5."""
    p = data.person[u]
    score = pool(data.hand[p["liked"]], APP_TEMPERATURE)
    if len(p["disliked"]):
        score = score - APP_DISLIKE_PENALTY * np.maximum(data.hand[p["disliked"]].max(axis=0), 0)
    return score


class Logistic:
    """Logistic regression fitted with Newton's method (exact and deterministic), L2-regularized.
    Learns how much each similarity feature counts towards 'this person enjoyed this book'."""

    def __init__(self, l2: float = 1.0) -> None:
        self.l2 = l2

    def fit(self, x: np.ndarray, y: np.ndarray) -> "Logistic":
        self.mean, self.std = x.mean(axis=0), x.std(axis=0) + 1e-6
        z = np.hstack([(x - self.mean) / self.std, np.ones((len(x), 1))])
        w = np.zeros(z.shape[1])
        reg = self.l2 * np.eye(z.shape[1])
        reg[-1, -1] = 0.0
        for _ in range(30):
            prob = 1 / (1 + np.exp(-np.clip(z @ w, -30, 30)))
            grad = z.T @ (prob - y) + reg @ w
            hess = (z * (prob * (1 - prob))[:, None]).T @ z + reg
            step = np.linalg.solve(hess, grad)
            w -= step
            if np.abs(step).max() < 1e-7:
                break
        self.w = w
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        return ((x - self.mean) / self.std) @ self.w[:-1]

    @property
    def weights(self) -> np.ndarray:
        return self.w[:-1]


def training_rows(data: Data, people: list[str], temperature: float | None, seed: int):
    """Examples from train people: every book they enjoyed (label 1); books they rated 3 or lower and
    a sample of books they never rated (label 0). Returns features, labels and the person of each row."""
    rng = np.random.default_rng(seed)
    xs, ys, owner = [], [], []
    n_books = len(data.book_ids)
    for pi, u in enumerate(people):
        p = data.person[u]
        feats = features(data, u, temperature)
        pos = p["enjoyed"]
        # The CF feature must not include this person's own ratings (they are the labels): leave them out.
        own = np.zeros(n_books, dtype=np.float32)
        own[pos] = 1
        co = data.co[p["liked"]] - own[None, :]
        den = np.sqrt(np.outer(np.maximum(data.film_fans[p["liked"]] - 1, 0), np.maximum(data.popularity - own, 0)))
        feats[:, CF_COLUMN] = np.divide(co, den, out=np.zeros_like(co), where=den > 0).mean(axis=0)
        rated = {b for b, _ in p["rated"]}
        low = [b for b, r in p["rated"] if r < LIKED]
        unrated = np.setdiff1d(np.arange(n_books), np.fromiter(rated, dtype=int, count=len(rated)))
        n_neg = min(len(unrated), NEGATIVES_PER_POSITIVE * len(pos))
        neg = np.concatenate([np.array(low, dtype=int), rng.choice(unrated, size=n_neg, replace=False)])
        xs.append(feats[np.concatenate([pos, neg])])
        ys.append(np.concatenate([np.ones(len(pos)), np.zeros(len(neg))]))
        owner.append(np.full(len(pos) + len(neg), pi))
    return np.vstack(xs), np.concatenate(ys), np.concatenate(owner)


# ---------------------------------------------------------------- metrics

def rank_metrics(scores: np.ndarray, enjoyed: np.ndarray, rng: np.random.Generator) -> tuple[float, float, float]:
    jitter = rng.random(len(scores)) * 1e-9          # break exact ties fairly
    top = np.argsort(-(scores + jitter))[:K]
    hits = np.isin(top, enjoyed)
    dcg = float((hits / np.log2(np.arange(2, K + 2))).sum())
    idcg = float((1 / np.log2(np.arange(2, min(len(enjoyed), K) + 2))).sum())
    return float(hits.any()), float(hits.sum() / len(enjoyed)), dcg / idcg


def evaluate(data: Data, people: list[str], score_fn, seed: int = 0) -> np.ndarray:
    """Per-person metrics, shape people x 3 (Hit@10, Recall@10, NDCG@10)."""
    rng = np.random.default_rng(seed)
    return np.array([rank_metrics(score_fn(u), data.person[u]["enjoyed"], rng) for u in people])


def mean_ci(values: np.ndarray, rng: np.random.Generator) -> tuple[float, float, float]:
    idx = rng.integers(0, len(values), size=(BOOTSTRAP, len(values)))
    means = values[idx].mean(axis=1)
    return float(values.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def paired(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> tuple[float, float, float, float]:
    """Difference a - b on the same people: mean, 95% CI (bootstrap) and a two-sided p-value
    (sign-flip permutation test)."""
    diff = a - b
    mean, lo, hi = mean_ci(diff, rng)
    flips = rng.choice([-1.0, 1.0], size=(BOOTSTRAP, len(diff)))
    null = np.abs((flips * diff).mean(axis=1))
    p = (np.sum(null >= abs(diff.mean())) + 1) / (BOOTSTRAP + 1)
    return mean, lo, hi, float(p)


# ---------------------------------------------------------------- experiment

class Experiment:
    def __init__(self, data: Data, seed: int) -> None:
        self.data, self.seed = data, seed
        self.cache: dict = {}          # train rows and dev/test features per temperature

    def rows(self, temperature):
        key = ("rows", temperature)
        if key not in self.cache:
            self.cache[key] = training_rows(self.data, self.data.people["train"], temperature, self.seed)
        return self.cache[key]

    def eval_features(self, group: str, temperature):
        key = (group, temperature)
        if key not in self.cache:
            self.cache[key] = {u: features(self.data, u, temperature) for u in self.data.people[group]}
        return self.cache[key]

    def train(self, temperature, cols: list[int], fraction: float = 1.0, seed: int = 0) -> Logistic:
        x, y, owner = self.rows(temperature)
        if fraction < 1.0:
            n_people = len(self.data.people["train"])
            keep = np.random.default_rng(seed).choice(n_people, size=max(1, round(n_people * fraction)), replace=False)
            mask = np.isin(owner, keep)
            x, y = x[mask], y[mask]
        return Logistic().fit(x[:, cols], y)

    def run(self, model: Logistic, temperature, cols: list[int], group: str = "test") -> np.ndarray:
        feats = self.eval_features(group, temperature)
        return evaluate(self.data, self.data.people[group], lambda u: model.score(feats[u][:, cols]), self.seed)

    def free(self, temperature) -> None:
        for key in [k for k in self.cache if k[1] == temperature and k[0] != "rows"]:
            del self.cache[key]


def fmt_t(t) -> str:
    return "average" if t is None else f"{t:g}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--eval-dir", type=Path, default=ROOT / "data" / "amazon" / "eval_1000_1000")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=5, help="repeats per training-size setting")
    args = parser.parse_args()
    d = args.eval_dir
    out = d / "results"
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    started = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - started:6.0f}s] {msg}", flush=True)

    log("Loading catalog and ratings...")
    data = Data(d)
    test = data.people["test"]
    log(f"{len(data.film_ids)} films, {len(data.book_ids)} books; people with a liked film and an enjoyed book: "
        f"train {len(data.people['train'])}, dev {len(data.people['dev'])}, test {len(test)}")
    exp = Experiment(data, args.seed)
    all_cols = columns(COMPONENTS)
    results: dict[str, np.ndarray] = {}
    md: list[str] = ["# Results\n",
                     f"Test people: **{len(test):,}** (never used for training or choosing settings). "
                     f"Candidate books: **{len(data.book_ids):,}**. Films: {len(data.film_ids):,}.\n"]

    # ---- E3 first: choose the temperature on dev people
    log("E3: pooling temperature (choosing on dev)...")
    temp_rows = []
    for t in TEMPERATURES:
        model = exp.train(t, all_cols)
        dev = exp.run(model, t, all_cols, "dev").mean(axis=0)
        tst = exp.run(model, t, all_cols, "test")
        results[f"E3 temperature {fmt_t(t)}"] = tst
        temp_rows.append((t, dev, tst.mean(axis=0)))
        exp.free(t)  # keeps memory low; the chosen temperature's features are rebuilt below
        log(f"   T={fmt_t(t)}: dev NDCG@10 {dev[2]:.4f}, test NDCG@10 {tst.mean(axis=0)[2]:.4f}")
    best_t = max(temp_rows, key=lambda r: r[1][2])[0]
    log(f"   chosen on dev: T={fmt_t(best_t)}")

    # ---- main comparison
    log("Main comparison...")
    pop = data.popularity.copy()
    results["Most popular"] = evaluate(data, test, lambda u: pop, args.seed)
    results["Collaborative filtering (baseline)"] = evaluate(data, test, lambda u: cf_scores(data, u), args.seed)
    results["Hand-weighted (app)"] = evaluate(data, test, lambda u: hand_scores(data, u), args.seed)
    main_model = exp.train(best_t, all_cols)
    results["Learned weights (main)"] = exp.run(main_model, best_t, all_cols)
    main = results["Learned weights (main)"]
    cf_cols = columns(COMPONENTS, cf=True)
    results["Learned weights + CF"] = exp.run(exp.train(best_t, cf_cols), best_t, cf_cols)

    # ---- E1 components
    log("E1: removing components...")
    ablations = {
        "Overall vector only (no facets)": columns(["overall"]),
        "Facets only (no overall vector)": columns(COMPONENTS[1:]),
        "Plot facets only (themes, characters, story)": columns(PLOT),
        "Without plot facets": columns([c for c in COMPONENTS if c not in PLOT]),
        "Without dislikes": columns(COMPONENTS, dislikes=False),
    }
    for name, cols in ablations.items():
        results[f"E1 {name}"] = exp.run(exp.train(best_t, cols), best_t, cols)

    # ---- E2 training size
    log("E2: training data size...")
    sizes = [0.1, 0.25, 0.5, 1.0]
    size_rows, cf_size_rows = [], []
    train_people = data.people["train"]
    for frac in sizes:
        runs, cf_runs = [], []
        for r in range(args.repeats if frac < 1.0 else 1):
            runs.append(exp.run(exp.train(best_t, all_cols, frac, seed=r), best_t, all_cols).mean(axis=0))
            # the baseline on the same people (same seed picks the same subset of train people)
            n = max(1, round(len(train_people) * frac))
            keep = np.random.default_rng(r).choice(len(train_people), size=n, replace=False)
            data.set_behavior([train_people[i] for i in keep])
            cf_runs.append(evaluate(data, test, lambda u: cf_scores(data, u), args.seed).mean(axis=0))
        data.set_behavior(train_people)
        runs, cf_runs = np.array(runs), np.array(cf_runs)
        size_rows.append((frac, runs.mean(axis=0), runs.std(axis=0)))
        cf_size_rows.append((frac, cf_runs.mean(axis=0), cf_runs.std(axis=0)))
        log(f"   {frac:.0%} of train people: main NDCG@10 {runs.mean(axis=0)[2]:.4f}, "
            f"CF NDCG@10 {cf_runs.mean(axis=0)[2]:.4f}")

    # ---- learned weights with bootstrap over train people
    log("Learned weights (bootstrap over train people)...")
    x, y, owner = exp.rows(best_t)
    n_train = len(data.people["train"])
    boot = []
    for b in range(50):
        pick = np.random.default_rng(1000 + b).integers(0, n_train, size=n_train)
        counts = np.bincount(pick, minlength=n_train)
        reps = counts[owner]
        mask = reps > 0
        xb, yb = np.repeat(x[mask], reps[mask], axis=0), np.repeat(y[mask], reps[mask])
        boot.append(Logistic().fit(xb[:, all_cols], yb).weights)
    boot = np.array(boot)
    names = COMPONENTS + [f"dislike: {c}" for c in COMPONENTS]

    # ---------------------------------------------------------------- tables
    log("Writing tables and charts...")
    metric_names = ["Hit@10", "Recall@10", "NDCG@10"]
    with (out / "metrics.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["condition"] + [f"{m}{s}" for m in metric_names for s in ("", " low", " high")])
        for name, vals in results.items():
            row = [name]
            for j in range(3):
                row += [f"{v:.4f}" for v in mean_ci(vals[:, j], rng)]
            w.writerow(row)

    def table(names_: list[str], reference: str | None = "Learned weights (main)") -> list[str]:
        head = "| Condition | Hit@10 | Recall@10 | NDCG@10 |" + (" NDCG@10 vs main | p |" if reference else "")
        lines = [head, "|---" * (6 if reference else 4) + "|"]
        for n in names_:
            vals = results[n]
            cells = []
            for j in range(3):
                m, lo, hi = mean_ci(vals[:, j], rng)
                cells.append(f"{m:.3f} ({lo:.3f}-{hi:.3f})")
            row = f"| {n} | " + " | ".join(cells) + " |"
            if reference:
                if n == reference:
                    row += " n/a | n/a |"
                else:
                    dm, dlo, dhi, p = paired(vals[:, 2], results[reference][:, 2], rng)
                    row += f" {dm:+.3f} ({dlo:+.3f} to {dhi:+.3f}) | {p:.3f} |"
            lines.append(row)
        return lines + [""]

    main_names = ["Most popular", "Collaborative filtering (baseline)", "Hand-weighted (app)",
                  "Learned weights (main)", "Learned weights + CF"]
    md += ["## Main comparison\n", "Mean over test people, 95% confidence interval in brackets. The last two "
           "columns compare each condition with the main approach on the same people (paired bootstrap and "
           "sign-flip permutation test).\n"] + table(main_names)
    md += ["## E1: removing components (main approach retrained without each part)\n"]
    md += table(["Learned weights (main)"] + [f"E1 {n}" for n in ablations])
    md += [f"## E2: training data size (share of the {n_train:,} train people; mean ± sd of {args.repeats} repeats)\n",
           "| Train people | Main: Hit@10 | Main: NDCG@10 | Baseline (CF): Hit@10 | Baseline (CF): NDCG@10 |",
           "|---|---|---|---|---|"]
    for (frac, m, s), (_, cm, cs) in zip(size_rows, cf_size_rows):
        md.append(f"| {frac:.0%} ({round(n_train * frac):,}) | {m[0]:.3f} ± {s[0]:.3f} | {m[2]:.3f} ± {s[2]:.3f} | "
                  f"{cm[0]:.3f} ± {cs[0]:.3f} | {cm[2]:.3f} ± {cs[2]:.3f} |")
    md += ["", "## E3: pooling temperature (chosen on dev people, reported on test)\n",
           "| Temperature | Dev NDCG@10 | Test Hit@10 | Test NDCG@10 |", "|---|---|---|---|"]
    for t, dev, tst in temp_rows:
        md.append(f"| {fmt_t(t)}{' (chosen)' if t == best_t else ''} | {dev[2]:.3f} | {tst[0]:.3f} | {tst[2]:.3f} |")
    md += ["", "Low temperature = a book only needs to match one of a person's tastes strongly; "
           "\"average\" = a book is compared with the blend of all their films.\n",
           "## Learned weights (main approach)\n",
           "Standardized logistic-regression coefficients: how much one standard deviation of each similarity "
           "raises the odds that a person enjoyed the book. 95% interval from 50 bootstrap resamples of "
           "train people.\n", "| Feature | Weight | 95% interval |", "|---|---|---|"]
    for i, n in enumerate(names):
        md.append(f"| {n} | {main_model.weights[i]:+.3f} | {np.percentile(boot[:, i], 2.5):+.3f} to "
                  f"{np.percentile(boot[:, i], 97.5):+.3f} |")
    md += ["", "## Data used\n", "| Component | Share of works with it |", "|---|---|"]
    md += [f"| {c} | {data.coverage[c]:.0%} |" for c in COMPONENTS] + [""]
    (out / "results.md").write_text("\n".join(md), encoding="utf-8")

    # ---------------------------------------------------------------- charts
    def bars(names_, labels, path, title, highlight):
        fig, axes = plt.subplots(1, 2, figsize=(9.6, 0.45 * len(names_) + 1.4), sharey=True)
        for ax, j, metric in ((axes[0], 0, "Hit@10"), (axes[1], 2, "NDCG@10")):
            ms = [mean_ci(results[n][:, j], rng) for n in names_]
            ys = np.arange(len(names_))
            ax.barh(ys, [m[0] for m in ms], height=0.6,
                    color=[MAIN if n == highlight else REF for n in names_])
            ax.errorbar([m[0] for m in ms], ys, xerr=[[m[0] - m[1] for m in ms], [m[2] - m[0] for m in ms]],
                        fmt="none", ecolor=INK, elinewidth=1, capsize=3)
            for yy, m in zip(ys, ms):
                ax.text(m[2] + 0.004, yy, f"{m[0]:.3f}", va="center", fontsize=8.5, color=INK)
            ax.set_title(metric)
            ax.set_xlim(0, max(m[2] for m in ms) * 1.22 + 1e-6)
        axes[0].set_yticks(np.arange(len(names_)), labels)
        axes[0].invert_yaxis()
        fig.suptitle(title, x=0.01, ha="left", fontsize=11.5, color=INK)
        fig.tight_layout()
        fig.savefig(out / path, dpi=200)
        plt.close(fig)

    bars(main_names, ["Most popular", "Collaborative\nfiltering (baseline)", "Hand-weighted\n(app)",
                      "Learned weights\n(main)", "Learned weights\n+ CF"],
         "fig_main_comparison.png", "Finding the books people enjoyed (test people; bars = 95% CI)",
         "Learned weights (main)")
    e1 = ["Learned weights (main)"] + [f"E1 {n}" for n in ablations]
    bars(e1, ["All components (main)"] + [n.replace(" (", "\n(") for n in ablations], "fig_e1_components.png",
         "E1: removing one component at a time", "Learned weights (main)")

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    xs = [100 * f for f, _, _ in size_rows]
    ax.errorbar(xs, [m[2] for _, m, _ in size_rows], yerr=[s[2] for _, _, s in size_rows], color=MAIN,
                marker="o", markersize=7, linewidth=2, capsize=3, label="Learned weights (main)")
    ax.errorbar(xs, [m[2] for _, m, _ in cf_size_rows], yerr=[s[2] for _, _, s in cf_size_rows], color=INK,
                marker="s", markersize=6, linewidth=1.5, capsize=3, label="Collaborative filtering (baseline)")
    hand = results["Hand-weighted (app)"][:, 2].mean()
    ax.axhline(hand, color=REF, linestyle="--", linewidth=1.4, label="Hand-weighted (no training)")
    ax.set_xscale("log")
    ax.set_xticks(xs, [f"{x:g}%" for x in xs])
    ax.minorticks_off()
    ax.set_xlabel(f"Share of train people used for training ({n_train:,} = 100%)")
    ax.set_ylabel("Test NDCG@10")
    ax.set_title("E2: more training data (main approach vs. baseline)")
    ax.legend(fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out / "fig_e2_training_size.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    finite = [r for r in temp_rows if r[0] is not None]
    avg = [r for r in temp_rows if r[0] is None]
    ax.plot([r[0] for r in finite], [r[1][2] for r in finite], color=MAIN, marker="o", markersize=7, linewidth=2,
            label="Dev people (used to choose)")
    ax.plot([r[0] for r in finite], [r[2][2] for r in finite], color=INK, marker="s", markersize=6, linewidth=1.5,
            linestyle="--", label="Test people")
    if avg:
        ax.axhline(avg[0][2][2], color=REF, linestyle=":", linewidth=1.6, label="Plain average (test)")
    ax.set_xscale("log")
    ax.set_xlabel("Pooling temperature (low = best single match, high = blend of all favorites)")
    ax.set_ylabel("NDCG@10")
    ax.set_title("E3: how a person's several favorites are combined")
    ax.legend(fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out / "fig_e3_temperature.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    order = list(range(len(COMPONENTS)))
    ws = main_model.weights[order]
    lo = np.percentile(boot[:, order], 2.5, axis=0)
    hi = np.percentile(boot[:, order], 97.5, axis=0)
    ys = np.arange(len(order))
    ax.barh(ys, ws, height=0.6, color=[MAIN if COMPONENTS[i] in PLOT else REF for i in order])
    ax.errorbar(ws, ys, xerr=[ws - lo, hi - ws], fmt="none", ecolor=INK, elinewidth=1, capsize=3)
    ax.set_yticks(ys, [COMPONENTS[i] + (" (plot)" if COMPONENTS[i] in PLOT else "") for i in order])
    ax.invert_yaxis()
    ax.axvline(0, color=INK, linewidth=0.8)
    ax.set_xlabel("Learned weight (standardized)")
    ax.set_title("What the trained model relies on")
    fig.tight_layout()
    fig.savefig(out / "fig_learned_weights.png", dpi=200)
    plt.close(fig)

    # ---------------------------------------------------------------- examples
    feats = exp.eval_features("test", best_t)
    ex = ["# Example recommendations (test people, main approach)\n",
          "Books marked ✓ are ones the person rated 4-5 stars (hidden from the model).\n"]
    for u in list(np.random.default_rng(args.seed).choice(test, size=min(6, len(test)), replace=False)):
        p = data.person[u]
        scores = main_model.score(feats[u][:, all_cols])
        top = np.argsort(-scores)[:K]
        enjoyed = set(p["enjoyed"].tolist())
        ex.append(f"## Person {u[:8]}\n")
        ex.append("**Films they liked:** " + "; ".join(data.title[data.film_ids[i]] for i in p["liked"][:12]) +
                  (" ..." if len(p["liked"]) > 12 else ""))
        ex.append("\n**Top 10 books recommended:**\n")
        ex += [f"{k + 1}. {data.title[data.book_ids[b]]}{' ✓' if b in enjoyed else ''}" for k, b in enumerate(top)]
        ex.append("\n**Books they enjoyed:** " + "; ".join(data.title[data.book_ids[b]] for b in p["enjoyed"]) + "\n")
    (out / "examples.md").write_text("\n".join(ex), encoding="utf-8")

    summary = {n: dict(zip(metric_names, map(float, v.mean(axis=0)))) for n, v in results.items()}
    summary["_chosen_temperature"] = fmt_t(best_t)
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    log(f"Done. Main approach NDCG@10 {main[:, 2].mean():.4f}, Hit@10 {main[:, 0].mean():.4f}. Wrote {out}")


if __name__ == "__main__":
    main()
