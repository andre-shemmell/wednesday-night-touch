/** Anti-repetition guard, diversity planner, and script refinement for The Wrap. */

import fs from 'node:fs';
import path from 'node:path';

export const OVERUSED_CLICHES = [
  'stone the crows',
  'strewth',
  'fair dinkum',
  'bloody oath',
  'you beauty',
  'have a squiz',
  'into the sheds',
  'right up their clobber',
  "g'day legends",
  'touch footy gold',
  'up the point takeaway',
];

export const COLD_OPEN_ARCHETYPES = [
  {
    id: 'stat_shock',
    label: 'Stat Shock Cold Open',
    guidance: 'Start immediately mid-conversation citing a bizarre stat or scoreline before saying the show name.',
  },
  {
    id: 'sideline_vignette',
    label: 'Sideline Detail Open',
    guidance: 'Open with a dry observation from the sidelines (car park, weather, ref whistle, spectator cameo) before pivoting to the recap.',
  },
  {
    id: 'gazza_first',
    label: 'Gazza Analytical Lead',
    guidance: 'Have Gazza speak FIRST with a deadpan tactical thesis, interrupting any standard radio greeting.',
  },
  {
    id: 'banter_dispute',
    label: 'Friendly Argument Open',
    guidance: 'Start with Mick and Gazza mildly disagreeing about who deserved Man of the Match or a turning point.',
  },
  {
    id: 'sponsor_cold_gag',
    label: 'Chippy Shop Cold Open',
    guidance: 'Start with a quick comic moment from The Point Takeaway fryers or ladder stakes without saying welcome back.',
  },
  {
    id: 'headline_interruption',
    label: 'Breaking Ladder Angle',
    guidance: 'Start focused on what tonight meant for the Redlands Wednesday Seniors finals ladder before walking through tries.',
  },
];

function stripStageMarkup(text = '') {
  return String(text)
    .replace(/<[^>]+>/g, ' ')
    .replace(/\|[^|]+\|/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function escapeRegex(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function cosineSimilarity(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length || a.length === 0) return 0;
  let dot = 0;
  let na = 0;
  let nb = 0;
  for (let i = 0; i < a.length; i += 1) {
    dot += a[i] * b[i];
    na += a[i] * a[i];
    nb += b[i] * b[i];
  }
  if (!na || !nb) return 0;
  return dot / (Math.sqrt(na) * Math.sqrt(nb));
}

async function embedViaGemini2(text, apiKey) {
  if (!apiKey) return null;
  try {
    const res = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:embedContent?key=${encodeURIComponent(apiKey)}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model: 'models/gemini-embedding-2',
          content: { parts: [{ text: text.slice(0, 14000) }] },
          taskType: 'SEMANTIC_SIMILARITY',
          outputDimensionality: 768,
        }),
      }
    );
    if (!res.ok) return null;
    const data = await res.json();
    return data?.embedding?.values || null;
  } catch {
    return null;
  }
}

export function loadRecentEpisodes(audioDir, limit = 3) {
  if (!fs.existsSync(audioDir)) return [];
  const files = fs
    .readdirSync(audioDir)
    .filter((f) => /^the-wrap-.*\.json$/.test(f))
    .map((f) => path.join(audioDir, f));

  const parsed = [];
  for (const fp of files) {
    try {
      const data = JSON.parse(fs.readFileSync(fp, 'utf8'));
      if (Array.isArray(data?.transcript) && data.transcript.length > 0) {
        parsed.push(data);
      }
    } catch {
      // ignore malformed JSON
    }
  }
  parsed.sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
  return parsed.slice(0, limit);
}

export function auditScriptRepetition(script, recentEpisodes = []) {
  const turns = Array.isArray(script) ? script : [];
  const fullText = turns.map((t) => stripStageMarkup(t?.text || '')).join(' ').toLowerCase();
  const rawFullText = turns.map((t) => t?.text || '').join(' ').toLowerCase();
  const issues = [];

  // 1. Check overused phrase budget
  const phraseHits = {};
  let totalClicheHits = 0;
  for (const phrase of OVERUSED_CLICHES) {
    const rx = new RegExp(`(?<!\\w)${escapeRegex(phrase)}(?!\\w)`, 'gi');
    const matches = rawFullText.match(rx) || [];
    if (matches.length > 0) {
      phraseHits[phrase] = matches.length;
      totalClicheHits += matches.length;
    }
  }

  if (totalClicheHits > 2) {
    issues.push(`cliche_overuse: ${totalClicheHits} overused phrases (${Object.keys(phraseHits).join(', ')})`);
  }
  for (const [phrase, count] of Object.entries(phraseHits)) {
    if (count > 1) {
      issues.push(`repeated_same_phrase_in_episode: "${phrase}" used ${count}x`);
    }
  }

  // 2. Structural opener / Turn-2 / closer lock detection
  const firstTurn = stripStageMarkup(turns[0]?.text || '').toLowerCase();
  const secondTurnRaw = (turns[1]?.text || '').toLowerCase();
  const lastTurn = stripStageMarkup(turns[turns.length - 1]?.text || '').toLowerCase();

  if (/^g'?day legends\b/.test(firstTurn) || firstTurn.includes('your weekly hit of touch footy')) {
    issues.push('formulaic_opener: "G\'day legends / weekly hit of touch footy" template');
  }
  if (/,\s*mick\.\s*\|fair dinkum\|/i.test(secondTurnRaw)) {
    issues.push('turn2_fair_dinkum_lock: Turn 2 uses "<summary>, Mick. |fair dinkum|" template');
  }
  if (lastTurn.endsWith('up the point takeaway!')) {
    issues.push('formulaic_signoff: ends with exact "Up the Point Takeaway!" catchphrase');
  }

  // 3. Cross-episode opener & phrase collision against last 3 episodes
  const recentOpeners = recentEpisodes
    .map((ep) => stripStageMarkup(ep?.transcript?.[0]?.text || '').toLowerCase().slice(0, 48))
    .filter(Boolean);
  if (recentOpeners.some((op) => firstTurn.slice(0, 48) === op)) {
    issues.push('duplicate_opener_prefix_vs_recent_episode');
  }

  const recentPhraseSet = new Set();
  for (const ep of recentEpisodes.slice(0, 2)) {
    const epRaw = (ep?.transcript || []).map((t) => t?.text || '').join(' ').toLowerCase();
    for (const phrase of OVERUSED_CLICHES) {
      if (new RegExp(`(?<!\\w)${escapeRegex(phrase)}(?!\\w)`, 'i').test(epRaw)) {
        recentPhraseSet.add(phrase);
      }
    }
  }
  const consecutiveCollisions = Object.keys(phraseHits).filter((p) => recentPhraseSet.has(p));
  if (consecutiveCollisions.length > 0) {
    issues.push(`recent_episode_slang_collision: ${consecutiveCollisions.join(', ')}`);
  }

  return {
    passed: issues.length === 0,
    turnCount: turns.length,
    totalClicheHits,
    phraseHits,
    issues,
    plainTranscript: fullText,
  };
}

export async function auditAndRefineScript(script, options = {}) {
  const { recentEpisodes = [], apiKey = '', episodeMeta = {} } = options;
  const deterministic = auditScriptRepetition(script, recentEpisodes);

  // Compute semantic opener similarity vs recent episodes via gemini-embedding-2 (best-effort)
  let maxOpenerSim = 0;
  if (apiKey && recentEpisodes.length > 0 && Array.isArray(script) && script.length >= 2) {
    const curOpen = script.slice(0, 2).map((t) => stripStageMarkup(t.text)).join(' ');
    const curVec = await embedViaGemini2(curOpen, apiKey);
    if (curVec) {
      for (const ep of recentEpisodes.slice(0, 3)) {
        const prevOpen = (ep.transcript || []).slice(0, 2).map((t) => stripStageMarkup(t.text)).join(' ');
        const prevVec = await embedViaGemini2(prevOpen, apiKey);
        if (prevVec) {
          maxOpenerSim = Math.max(maxOpenerSim, cosineSimilarity(curVec, prevVec));
        }
      }
    }
  }

  const needsRewrite = !deterministic.passed || maxOpenerSim >= 0.87;
  if (!needsRewrite || !apiKey) {
    return {
      script,
      refined: false,
      deterministic,
      maxOpenerSim: Number(maxOpenerSim.toFixed(4)),
    };
  }

  const archetype = COLD_OPEN_ARCHETYPES[Math.abs((episodeMeta?.round || '').length + recentEpisodes.length) % COLD_OPEN_ARCHETYPES.length];
  const rewritePrompt = [
    'You are the Senior Producer for "The Wrap" (Point Takeaway touch footy podcast, hosts Mick and Gazza).',
    'The draft script below triggered repetition flags compared to recent episodes:',
    ...deterministic.issues.map((i) => `- ${i}`),
    maxOpenerSim >= 0.87 ? `- High semantic opener similarity (${maxOpenerSim.toFixed(3)}) vs recent episodes` : '',
    '',
    `REQUIRED STRUCTURAL REFRESH: Use archetype "${archetype.label}" — ${archetype.guidance}`,
    'STRICT ANTI-CLICHE RULES:',
    '1. Preserve ALL factual match numbers, dates, opponents, try-scorers, and real SMS details accurately.',
    `2. DO NOT start Turn 1 with "G'day legends" or "your weekly hit of touch footy".`,
    '3. DO NOT use "|fair dinkum|" or start Turn 2 with "<summary>, Mick. |fair dinkum|".',
    '4. BAN these overused phrases entirely: "stone the crows", "strewth", "bloody oath", "you beauty", "have a squiz", "into the sheds", "Up the Point Takeaway!".',
    '5. Vary turn count (use 11, 12, 14, or 15 natural turns — not 13) and create a distinct closing line.',
    'Return ONLY a valid JSON array of { "speaker": "Mick" | "Gazza", "style": string, "text": string }.',
    '',
    'DRAFT SCRIPT TO REFRESH:',
    JSON.stringify(script),
  ]
    .filter(Boolean)
    .join('\n');

  const rewriteModels = ['gemini-3.5-flash-lite', 'gemini-3.7-flash', 'gemini-3.8-flash'];
  for (const model of rewriteModels) {
    try {
      const res = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${encodeURIComponent(apiKey)}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            contents: [{ parts: [{ text: rewritePrompt }] }],
            generationConfig: { responseMimeType: 'application/json', temperature: 0.7 },
          }),
        }
      );
      if (res.status === 429 || res.status === 404) {
        continue;
      }
      if (res.ok) {
        const payload = await res.json();
        const raw = payload?.candidates?.[0]?.content?.parts?.[0]?.text || '';
        const refreshed = JSON.parse(raw);
        if (Array.isArray(refreshed) && refreshed.length >= 6) {
          const postAudit = auditScriptRepetition(refreshed, recentEpisodes);
          return {
            script: refreshed,
            refined: true,
            modelUsed: model,
            archetypeUsed: archetype.id,
            deterministicBefore: deterministic,
            deterministic: postAudit,
            maxOpenerSim: Number(maxOpenerSim.toFixed(4)),
          };
        }
      }
    } catch {
      // try next fallback model
    }
  }

  return {
    script,
    refined: false,
    deterministic,
    maxOpenerSim: Number(maxOpenerSim.toFixed(4)),
  };
}
