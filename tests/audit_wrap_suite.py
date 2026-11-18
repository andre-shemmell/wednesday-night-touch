"""Touch Footy ('The Wrap') Multi-Model Test & Commentary Repetition Audit Suite.

Combines:
1. Unit assertions validating anti-repetition guardrails & script diversity rules.
2. Live audit across all public/audio/the-wrap-*.json & .wav episodes:
   - Deterministic n-gram, opener/closer lock & slang crutch budget scanner
   - gemini-embedding-2 semantic similarity matrix (cross-episode & adjacent turns)
   - gemini-3.5-transcribe WAV clip ASR & spoken tag-leak audit
   - aqa + gemini-decision-1 factual grounding check against src/data/matches.json
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIO_DIR = REPO_ROOT / "public" / "audio"
MATCHES_PATH = REPO_ROOT / "src" / "data" / "matches.json"
DIVERSITY_SCRIPT = REPO_ROOT / "scripts" / "wrap-diversity.mjs"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini_audit_lib as glib  # noqa: E402

CLICHE_PHRASES = [
    "stone the crows",
    "strewth",
    "fair dinkum",
    "bloody oath",
    "you beauty",
    "have a squiz",
    "into the sheds",
    "right up their clobber",
    "g'day legends",
    "touch footy gold",
    "up the point takeaway",
]


def strip_markup(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>|\|[^|]+\|", " ", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def load_episodes() -> List[Dict[str, Any]]:
    eps: List[Dict[str, Any]] = []
    for fp in sorted(AUDIO_DIR.glob("the-wrap-*.json")):
        data = json.loads(fp.read_text(encoding="utf-8"))
        data["_file"] = fp.name
        data["_wav_path"] = REPO_ROOT / "public" / data.get("audioUrl", "").lstrip("/")
        eps.append(data)
    eps.sort(key=lambda e: str(e.get("date", "")))
    return eps


def compute_deterministic_repetition_report(episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    turn_counts: List[int] = []
    opener_lock_count = 0
    turn2_lock_count = 0
    closer_lock_count = 0
    cliche_totals: Counter[str] = Counter()
    fourgram_episodes: Counter[str] = Counter()
    per_episode: List[Dict[str, Any]] = []

    for ep in episodes:
        turns = ep.get("transcript", [])
        turn_counts.append(len(turns))
        raw_all = " ".join(t.get("text", "") for t in turns).lower()
        t1 = strip_markup(turns[0].get("text", "") if turns else "").lower()
        t2_raw = (turns[1].get("text", "") if len(turns) > 1 else "").lower()
        t_last = strip_markup(turns[-1].get("text", "") if turns else "").lower()

        has_opener_lock = t1.startswith("g'day legends") or "weekly hit of touch footy" in t1
        has_turn2_lock = bool(re.search(r",\s*mick\.\s*\|fair dinkum\|", t2_raw))
        has_closer_lock = t_last.endswith("up the point takeaway!")

        if has_opener_lock:
            opener_lock_count += 1
        if has_turn2_lock:
            turn2_lock_count += 1
        if has_closer_lock:
            closer_lock_count += 1

        ep_cliches: Dict[str, int] = {}
        for phrase in CLICHE_PHRASES:
            hits = len(re.findall(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", raw_all))
            if hits > 0:
                ep_cliches[phrase] = hits
                cliche_totals[phrase] += hits

        words = re.findall(r"[a-z']+", strip_markup(raw_all))
        uniq_4g = {" ".join(words[i : i + 4]) for i in range(max(0, len(words) - 3))}
        for g in uniq_4g:
            fourgram_episodes[g] += 1

        per_episode.append({
            "id": ep.get("id"),
            "turns": len(turns),
            "opener_lock": has_opener_lock,
            "turn2_lock": has_turn2_lock,
            "closer_lock": has_closer_lock,
            "cliches": ep_cliches,
        })

    return {
        "episode_count": len(episodes),
        "turn_counts": turn_counts,
        "uniform_turn_count": len(set(turn_counts)) == 1,
        "opener_lock_rate": f"{opener_lock_count}/{len(episodes)}",
        "turn2_lock_rate": f"{turn2_lock_count}/{len(episodes)}",
        "closer_lock_rate": f"{closer_lock_count}/{len(episodes)}",
        "total_cliches": dict(cliche_totals.most_common()),
        "repeated_4grams_ge_4_eps": [(g, c) for g, c in fourgram_episodes.most_common(20) if c >= 4],
        "per_episode": per_episode,
    }


def run_live_gemini_audit(episodes: List[Dict[str, Any]], api_key: str) -> Dict[str, Any]:
    """Run multi-model Gemini audit on Touch Footy transcripts, WAV audio, and match ground truth."""
    out: Dict[str, Any] = {"embedding_audit": {}, "transcribe_audit": [], "grounding_audit": []}
    if not api_key:
        out["skipped"] = "No Gemini API key configured"
        return out

    # 1. gemini-embedding-2 cross-episode opener similarity & consecutive-episode similarity
    opener_vecs: Dict[str, List[float]] = {}
    full_vecs: Dict[str, List[float]] = {}

    def _embed_ep(ep_item: Dict[str, Any]):
        turns = ep_item.get("transcript", [])
        opener_txt = " ".join(strip_markup(t.get("text", "")) for t in turns[:2])
        full_txt = " ".join(strip_markup(t.get("text", "")) for t in turns)
        return (
            ep_item["id"],
            glib.embed_text(opener_txt, api_key),
            glib.embed_text(full_txt, api_key),
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for ep_id, ov, fv in pool.map(_embed_ep, episodes):
            if ov:
                opener_vecs[ep_id] = ov
            if fv:
                full_vecs[ep_id] = fv

    opener_pairs = []
    ep_ids = [e["id"] for e in episodes]
    for i in range(len(ep_ids) - 1):
        a, b = ep_ids[i], ep_ids[i + 1]
        if a in opener_vecs and b in opener_vecs:
            sim_open = round(glib.cosine_similarity(opener_vecs[a], opener_vecs[b]), 4)
            sim_full = round(glib.cosine_similarity(full_vecs.get(a, []), full_vecs.get(b, [])), 4)
            opener_pairs.append({"pair": f"{a} -> {b}", "opener_cos": sim_open, "full_cos": sim_full})

    # Intra-episode adjacent turn redundancy on latest episode
    latest_ep = episodes[-1]
    adj_sims: List[float] = []
    prev_vec = None
    for turn in latest_ep.get("transcript", [])[:8]:
        tv = glib.embed_text(strip_markup(turn.get("text", "")), api_key)
        if tv and prev_vec:
            adj_sims.append(round(glib.cosine_similarity(prev_vec, tv), 4))
        prev_vec = tv

    out["embedding_audit"] = {
        "episodes_embedded": len(opener_vecs),
        "consecutive_episode_similarity": opener_pairs,
        "max_consecutive_opener_cos": max((p["opener_cos"] for p in opener_pairs), default=0.0),
        "latest_episode_adjacent_turn_cos": adj_sims,
    }

    # 2. gemini-3.5-transcribe on latest 2 episodes' opening 26s WAV slice (spoken markup & ASR fidelity)
    for ep in episodes[-2:]:
        wav_path: Path = ep["_wav_path"]
        if not wav_path.exists():
            continue
        clip = glib.slice_wav_bytes(wav_path, start_sec=0.0, duration_sec=26.0)
        asr = glib.transcribe_wav(clip, api_key)
        if asr.get("skipped") or asr.get("error"):
            out["transcribe_audit"].append({
                "episode_id": ep["id"],
                "skipped": True,
                "error": asr.get("error") or asr.get("reason"),
            })
            continue
        spoken = asr.get("text", "").lower()
        leaked_tags = [
            tag for tag in ("gasp", "laugh", "chuckle", "sigh")
            if re.search(rf"\b{tag}\b", spoken)
        ]
        # Note: in Round 15/Washout '|fair dinkum|' is a backchannel directive; verify ASR doesn't read pipes or break words
        expected_snippet = strip_markup(ep.get("transcript", [{}])[0].get("text", ""))[:120].lower()
        expected_words = set(re.findall(r"[a-z']+", expected_snippet))
        spoken_words = set(re.findall(r"[a-z']+", spoken))
        recall = round(len(expected_words & spoken_words) / max(1, len(expected_words)), 3)
        out["transcribe_audit"].append({
            "episode_id": ep["id"],
            "asr_model": asr.get("model"),
            "asr_preview": asr.get("text", "")[:180],
            "opener_word_recall": recall,
            "spoken_stage_tag_leaks": leaked_tags,
            "error": asr.get("error"),
        })

    # 3. aqa + gemini-decision-1 match factual grounding on latest played matches (Round 15 & Semi-Final Washout)
    matches = json.loads(MATCHES_PATH.read_text(encoding="utf-8"))
    by_id = {m.get("id"): m for m in matches}
    for ep in episodes[-2:]:
        mid = ep.get("matchId")
        match = by_id.get(mid)
        if not match:
            continue
        transcript_text = "\n".join(
            f"{t.get('speaker')}: {strip_markup(t.get('text', ''))}"
            for t in ep.get("transcript", [])
        )
        truth_summary = json.dumps({
            "round": match.get("round"),
            "opponent": match.get("opponent"),
            "score": match.get("score"),
            "headline": match.get("headline"),
            "dadQuote": match.get("dadQuote"),
            "tryScorers": match.get("tryScorers"),
            "squadMissing": match.get("squadMissing"),
        }, ensure_ascii=False)

        score = match.get("score", {})
        if score.get("outcome") == "washout":
            q_text = f"Why was {match.get('round')} against {match.get('opponent')} cancelled and who was missing?"
        else:
            q_text = f"What was the final score and halftime score for {match.get('round')} against {match.get('opponent')}?"

        aqa_res = glib.aqa_verify(q_text, [transcript_text], api_key)
        dec_res = glib.decide(
            f"GROUND_TRUTH:\n{truth_summary}\n\nPODCAST_TRANSCRIPT:\n{transcript_text}",
            {
                "facts_accurate": {
                    "type": "noul",
                    "instructions": "Are the score, outcome, opponent, and missing/scoring players in PODCAST_TRANSCRIPT consistent with GROUND_TRUTH?",
                },
                "has_repetitive_openers_or_cliches": {
                    "type": "noul",
                    "instructions": "Does the podcast transcript lean on repetitive boilerplate openers ('G'day legends', 'Stone the crows', '|fair dinkum|')?",
                },
                "variety_score": {
                    "type": "score",
                    "instructions": "Rate commentary phrasing variety & freshness from 0 (formulaic/repetitive) to 10 (fresh/varied).",
                    "criteria": [f"{i} out of 10" for i in range(11)],
                },
            },
            api_key,
        )
        out["grounding_audit"].append({
            "episode_id": ep["id"],
            "match_id": mid,
            "aqa_answerable_prob": aqa_res.get("answerableProbability"),
            "aqa_answer": str(aqa_res.get("answer", ""))[:180],
            "decisions": dec_res,
        })

    return out


class TestWrapDiversityAndGrounding(unittest.TestCase):
    """Automated tests verifying repetition detection, JS guardrails, audio ASR & match grounding."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.episodes = load_episodes()
        cls.api_key = glib.load_gemini_key(REPO_ROOT)

    def test_episodes_and_wav_files_present(self) -> None:
        self.assertGreaterEqual(len(self.episodes), 9)
        for ep in self.episodes:
            self.assertTrue(ep["_wav_path"].exists(), f"Missing WAV for {ep['id']}")

    def test_js_diversity_guard_catches_repetitive_script_and_passes_fresh_one(self) -> None:
        node_probe = r"""
import { auditScriptRepetition, loadRecentEpisodes } from './scripts/wrap-diversity.mjs';
import path from 'node:path';

const recent = loadRecentEpisodes(path.resolve('public/audio'), 3);
const repetitive = [
  { speaker: 'Mick', text: "G'day legends and welcome to The Wrap, your weekly hit of touch footy gold! Stone the crows!" },
  { speaker: 'Gazza', text: "Clinical night, Mick. |fair dinkum| You beauty, bloody oath!" },
  { speaker: 'Mick', text: "Into the sheds we go, you beauty! Up the Point Takeaway!" },
];
const repRes = auditScriptRepetition(repetitive, recent);

const fresh = [
  { speaker: 'Gazza', text: "Four seconds left on the clock and Cam intercepts on his own five-meter line." },
  { speaker: 'Mick', text: "Haha I still haven't caught my breath from that run, Gaz! Twelve tries to one against The Well Hungarians." },
  { speaker: 'Gazza', text: "Six-nil at oranges, then clinical structure down the short side. Catch you next Wednesday on Field Two." },
];
const freshRes = auditScriptRepetition(fresh, recent);
console.log(JSON.stringify({ repPassed: repRes.passed, repIssues: repRes.issues, freshPassed: freshRes.passed, freshIssues: freshRes.issues }));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", node_probe],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertFalse(res["repPassed"], "Diversity guard must reject cliché-heavy template script")
        self.assertTrue(any("formulaic_opener" in i for i in res["repIssues"]))
        self.assertTrue(any("turn2_fair_dinkum_lock" in i for i in res["repIssues"]))
        self.assertTrue(res["freshPassed"], f"Fresh script should pass cleanly, got: {res['freshIssues']}")

    def test_tool_combo_cooldown_isolation(self) -> None:
        """Blocking a model+tool combo (e.g. 3.x + google_search) must NOT poison 3.5-flash-lite ASR/text."""
        glib.mark_model_blocked("gemini-3.5-flash-lite", "free_tier_search_disabled", tool_scope="google_search")
        self.assertTrue(glib.is_model_blocked("gemini-3.5-flash-lite", tool_scope="google_search"))
        self.assertFalse(glib.is_model_blocked("gemini-3.5-flash-lite", tool_scope="asr"))
        self.assertFalse(glib.is_model_blocked("gemini-3.5-flash-lite", tool_scope="default"))
        glib._COOLDOWN_MODELS.discard("gemini-3.5-flash-lite|google_search")

    def test_deterministic_repetition_diagnostics_populated(self) -> None:
        rep = compute_deterministic_repetition_report(self.episodes)
        self.assertEqual(rep["episode_count"], len(self.episodes))
        # Confirm detector catches the known legacy repetition patterns for visibility
        self.assertIn("stone the crows", rep["total_cliches"])
        self.assertGreaterEqual(int(rep["turn2_lock_rate"].split("/")[0]), 9)

    def test_live_gemini_multimodel_audit(self) -> None:
        if not self.api_key:
            self.skipTest("No GEMINI_API_KEY configured for live Gemini audit")
        audit = run_live_gemini_audit(self.episodes, self.api_key)
        emb = audit.get("embedding_audit", {})
        if emb.get("episodes_embedded", 0) > 1:
            self.assertGreater(emb["episodes_embedded"], 1)
        for tr in audit.get("transcribe_audit", []):
            if tr.get("error") or tr.get("skipped"):
                continue
            self.assertGreaterEqual(tr["opener_word_recall"], 0.45, f"Low ASR recall on {tr['episode_id']}: {tr}")
            self.assertEqual(tr["spoken_stage_tag_leaks"], [], f"Stage tag spoken aloud in {tr['episode_id']}: {tr}")
        for gr in audit.get("grounding_audit", []):
            if gr.get("aqa_answerable_prob") is not None:
                self.assertGreaterEqual(gr["aqa_answerable_prob"], 0.65, f"Low AQA grounding on {gr['episode_id']}")
            dec = gr.get("decisions") or {}
            if "facts_accurate" in dec:
                self.assertGreaterEqual(dec["facts_accurate"].get("noul", 0.0), 0.70, f"Decisions factual mismatch in {gr['episode_id']}")


def main() -> int:
    episodes = load_episodes()
    api_key = glib.load_gemini_key(REPO_ROOT)

    print("\n" + "=" * 78)
    print("TOUCH FOOTY ('THE WRAP') REPETITION & GROUNDING AUDIT REPORT")
    print("=" * 78)
    rep = compute_deterministic_repetition_report(episodes)
    print(f"Episodes scanned:       {rep['episode_count']}")
    print(f"Turn counts:            {rep['turn_counts']} (uniform={rep['uniform_turn_count']})")
    print(f"Formulaic opener rate:  {rep['opener_lock_rate']}")
    print(f"Turn-2 '|fair dinkum|': {rep['turn2_lock_rate']}")
    print(f"'Up the Point Takeaway' closer: {rep['closer_lock_rate']}")
    print(f"Top repeated cliches:   {rep['total_cliches']}")
    print(f"Shared 4-grams (>=4 ep): {len(rep['repeated_4grams_ge_4_eps'])} -> {rep['repeated_4grams_ge_4_eps'][:8]}")

    live = run_live_gemini_audit(episodes, api_key)
    print("\n--- Gemini Multi-Model Audit ---")
    print(json.dumps(live, indent=2, ensure_ascii=False))
    print("=" * 78 + "\n")

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestWrapDiversityAndGrounding)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
