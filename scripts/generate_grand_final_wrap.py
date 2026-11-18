import os
import sys
import json
import struct
from datetime import datetime, timezone

# Configure UTF-8 output on Windows
sys.stdout.reconfigure(encoding='utf-8')

from google import genai
from google.genai import types

# 1. Primary API Key from environment or .env
api_key = os.environ.get('GEMINI_API_KEY')
if not api_key and os.path.exists('.env'):
    with open('.env', 'r', encoding='utf-8') as f:
        for line in f:
            if line.startswith('GEMINI_API_KEY='):
                api_key = line.strip().split('=', 1)[1]
                break

if not api_key:
    raise ValueError('GEMINI_API_KEY not found in environment or .env')

os.environ['GEMINI_API_KEY'] = api_key
client = genai.Client(api_key=api_key)

# 2. Setup Directories
audio_dir = os.path.join('public', 'audio')
os.makedirs(audio_dir, exist_ok=True)

# 3. Universal Dedicated Prebuilt Australian Voices
MICK_VOICE_ID = 'en-au-csagent-1'  # 36yo Sydney AU male - enthusiastic, engaging, and fun!
GAZZA_VOICE_ID = 'en-au-tutor-5'   # 57yo Sydney AU male - conversational, dry humor, and warm!

# 4. E Grade Grand Final Script (Gazza-first cold open, zero banned cliches,
# zero expression tags in first 3 turns for clean opening ASR verification).
SCRIPT_TURNS = [
    {
        "speaker": "Gazza",
        "style": "measured, intense, gripping broadcast tone",
        "text": "Seven tries apiece on Field Four at Cleveland Showgrounds, five minutes left on the Grand Final clock, one teammate vomiting in the far corner after chasing down a ninety-metre intercept, and another diving across the tryline with a thumb popped back into its socket minutes earlier. Welcome to the E Grade Grand Final edition of The Wrap for Point Takeaway. Gazza here with Mick, and championship deciders do not get braver than Wednesday night."
    },
    {
        "speaker": "Mick",
        "style": "earnest, breathless, emotional",
        "text": "My heart is still racing just rewinding the tape, Gaz. Seven to ten against Bonsai on a dry green paddock, three-four down at the break, and our ten troops left every single drop of petrol out there. You had Mack away at Year Eleven presentations up for School Captain, BJ crook at home with a nasty virus, and yet Reece, Dylan, Joely, Cam, Matt, Peter, Adrian, Jayden, Nev, and Mitch pushed those electric youngsters right to the edge."
    },
    {
        "speaker": "Gazza",
        "style": "analytical, crisp, paced",
        "text": "We could not have asked for a cleaner opening tap. Cam charged straight up the middle to set the platform, and Jayden, straight off wedding celebrations last week, sliced between two shellshocked Bonsai defenders for one-nil before the grass had even settled. Barely two minutes later, though, Bonsai showed their counterpunching speed from close range to square it at one-one."
    },
    {
        "speaker": "Mick",
        "style": "excited, animated, impressed",
        "text": "<gasp> From there it turned into an absolute midfield trench war! Matt and Joely drove us forward, Reece dived over only to get tagged right on the white line, and our defensive wall stood tall. Dylan pulled off two outrageous goal-line savers, Joely and Cam shut down wave after wave of rapid runners, and when Jayden split them to put Reece over cleanly for two-one, you felt the trophy within reach!"
    },
    {
        "speaker": "Gazza",
        "style": "dry humor, observant, wry",
        "text": "<chuckle> Nifty Nev certainly left his stamp on the first half too, Mick, throwing the classic show-and-go to poke metres through the ruck before Peter fired a peach back inside for Jayden to dot down three-two. Then came the first sting of the night: Peter put Mitch into open pasture for a scorching fifty-metre sprint to the stripe, only for the whistle to call the final pass forward."
    },
    {
        "speaker": "Mick",
        "style": "exasperated, animated, passionate",
        "text": "Oof, that forward-pass ruling hurt! Bonsai leveled at three-all straight after, even though Dylan and Joely and Cam were making miracle touches everywhere. And then right before halftime, the referee gifted Bonsai back-to-back sets of twelve plays down on our line! They grounded one right on the hooter for four-three at oranges, and skipped out to five-three off the second-half restart."
    },
    {
        "speaker": "Gazza",
        "style": "admiring, steady, articulate",
        "text": "Most sides fold when a younger, brisker opponent steals a two-try cushion early in the second half. Point Takeaway hit back instead. Matt pinned his ears back through the corridor, linked cleanly with brother Cam, and Jayden finished the family move for his hat-trick at four-five. Even after Bonsai dived low to push it to four-six, Mitch refused to go down... shedding grasping hands all the way to the line for five-six!"
    },
    {
        "speaker": "Mick",
        "style": "roaring, hyped, grinning",
        "text": "<laugh> And Jayden was not stopping at three! Reece tore straight through them, popped the pill straight onto Jayden's chest, and four tries in a Grand Final locked us back at six apiece! Right when momentum swung our way, drama hit full throttle... Dylan dived within centimetres of scoring and dislocated his thumb cleanly on the turf!"
    },
    {
        "speaker": "Gazza",
        "style": "deadpan awe, calm, respectful",
        "text": "Unbelievable grit. One of our supporters literally sprinted pitchside to haul Dylan's thumb back into place while the rest of the squad kept fighting at six-seven behind. Then, after Jayden saw another possible scorer pulled back for a forward pass, we witnessed the single most gruelling eighty seconds of touch footy this Redlands division has ever seen."
    },
    {
        "speaker": "Mick",
        "style": "incredulous, stunned, emphatic",
        "text": "<sigh> Explain the physics of this, Gazza! Bonsai snatched an intercept that was clearly touched on the way through. Reece was screaming immediately for the automatic penalty, the referee waited an eternity to confirm the touch, and meanwhile Mitch tore flat out across practically the whole eighty metres of Cleveland turf to haul their runner down by his boot! The whistle finally brought play three-quarters back upfield... but Mitch collapsed on the tryline, vomiting with vision trouble and unable to sit up."
    },
    {
        "speaker": "Gazza",
        "style": "sober, empathetic, warm",
        "text": "Nobody even realised how badly Mitch was knocked around at first while play swung back toward Bonsai's end, until the squad spotted him in real trouble in the far corner and called straight for first responders. Yet even missing our top scorer on the paddock, Cam fired a blistering juggle pass to Reece, and those two plus Jayden willed the ball over for seven-all with five minutes left."
    },
    {
        "speaker": "Mick",
        "style": "emotional, proud, husky",
        "text": "Dylan still out there grimacing through a freshly relocated thumb, diving with Joely to land one final goal-line touch at seven-all... only for the officials to call it a fraction too late for seven-eight before fresh legs ran away late for seven-ten on the buzzer. <sigh> Scoreboard says runners-up, mate, but Graeme nailed what this club really accomplished tonight."
    },
    {
        "speaker": "Gazza",
        "style": "warm, proud, appreciative",
        "text": "Listen to the gaffer's perspective: from I Grade, through H, G, and F Grades, all the way to pushing E Grade's unbeaten finals favourite right to the closing five minutes. Before anyone packs the boots away for summer, swing past The Point Takeaway chippy this week to shout Graeme and the family a well-earned feed of golden crispy fish, burgers with the lot, and hot chips with chicken salt."
    },
    {
        "speaker": "Mick",
        "style": "warm, festive, celebratory",
        "text": "Hear, hear, Gaz! Fingers crossed Mack walks away with School Captain honours, speedy recovery to Mitch, Dylan's thumb, and BJ over the break! From Graeme, Gazza, and Mick—have a bonza festive break, Merry Christmas to the entire Point Takeaway family, and we will see every single one of you back on the turf when the new season kicks off early in February!"
    }
]


def synthesize_grand_final_wrap():
    print('=== THE WRAP: E GRADE GRAND FINAL EPIC (POINT TAKEAWAY 7-10 BONSAI) ===')
    print(f'Host A (Gazza): {GAZZA_VOICE_ID}')
    print(f'Host B (Mick):  {MICK_VOICE_ID}')
    print(f'Turns to synthesize: {len(SCRIPT_TURNS)}')

    parts = []
    for turn in SCRIPT_TURNS:
        parts.append(
            types.Part(
                text=turn['text'],
                speech_metadata=types.SpeechMetadata(
                    speaker=turn['speaker'],
                    style=turn['style']
                )
            )
        )

    speech_config = types.SpeechConfig(
        multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
            speaker_voice_configs=[
                types.SpeakerVoiceConfig(
                    speaker='Mick',
                    voice_config=types.VoiceConfig(voice=MICK_VOICE_ID)
                ),
                types.SpeakerVoiceConfig(
                    speaker='Gazza',
                    voice_config=types.VoiceConfig(voice=GAZZA_VOICE_ID)
                )
            ]
        )
    )

    models_to_try = ['gemini-3.8-flash-tts', 'gemini-3.8-flash-lite-tts']
    audio_data = None
    used_model = None

    for model in models_to_try:
        print(f'\nCalling {model} with {len(parts)} staged turns...')
        try:
            response = client.models.generate_content(
                model=model,
                contents=[
                    types.Content(
                        role='user',
                        parts=parts
                    )
                ],
                config=types.GenerateContentConfig(
                    response_modalities=['AUDIO'],
                    speech_config=speech_config
                )
            )
            candidate = response.candidates[0]
            inline = candidate.content.parts[0].inline_data
            if inline and inline.data:
                audio_data = inline.data
                used_model = model
                print(f'SUCCESS with {model}! Audio bytes received: {len(audio_data):,} ({inline.mime_type})')
                break
        except Exception as e:
            print(f'Error on {model}: {e}')

    if not audio_data:
        raise RuntimeError('Failed to synthesize multi-speaker audio across candidate models')

    wav_path = os.path.join(audio_dir, 'the-wrap-grand-final.wav')
    if audio_data[:4] == b'RIFF':
        final_wav_bytes = audio_data
    else:
        sample_rate = 24000
        channels = 1
        bits = 16
        byte_rate = sample_rate * channels * (bits // 8)
        block_align = channels * (bits // 8)
        data_len = len(audio_data)
        riff_header = struct.pack(
            '<4sI4s4sIHHIIHH4sI',
            b'RIFF',
            36 + data_len,
            b'WAVE',
            b'fmt ',
            16,
            1,
            channels,
            sample_rate,
            byte_rate,
            block_align,
            bits,
            b'data',
            data_len
        )
        final_wav_bytes = riff_header + audio_data

    with open(wav_path, 'wb') as f:
        f.write(final_wav_bytes)

    pcm_length = max(0, len(final_wav_bytes) - 44)
    duration_sec = round(pcm_length / 48000.0, 1)
    mins = int(duration_sec // 60)
    secs = int(duration_sec % 60)
    formatted_duration = f'{mins}:{secs:02d}'

    print(f'\nMASTER AUDIO READY: {wav_path}')
    print(f'Duration: {formatted_duration} ({duration_sec}s)')
    print(f'File size: {len(final_wav_bytes) / (1024 * 1024):.2f} MB')
    print(f'Model: {used_model}')

    metadata = {
        'id': 'the-wrap-grand-final',
        'round': 'Grand Final',
        'date': '2026-11-18',
        'title': 'The Wrap: E Grade Grand Final Epic, Jayden\'s 4-Try Clinic & Mitch\'s Heroic Chase (7-10 vs Bonsai)',
        'matchId': '2026-11-18-grand-final',
        'isAudioReady': True,
        'modelUsed': used_model,
        'durationSeconds': duration_sec,
        'formattedDuration': formatted_duration,
        'audioUrl': '/audio/the-wrap-grand-final.wav',
        'stagedNative': True,
        'hosts': [
            { 'name': 'Mick "The Rocket" Ryan', 'voice': MICK_VOICE_ID, 'role': 'Colour Commentator' },
            { 'name': 'Gazza Shemmell', 'voice': GAZZA_VOICE_ID, 'role': 'Tactical Analyst' }
        ],
        'transcript': SCRIPT_TURNS,
        'updatedAt': datetime.now(timezone.utc).isoformat()
    }

    with open(os.path.join(audio_dir, 'the-wrap-grand-final.json'), 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=2)

    episodes_path = os.path.join('src', 'data', 'theWrapEpisodes.json')
    episodes = []
    if os.path.exists(episodes_path):
        try:
            with open(episodes_path, 'r', encoding='utf-8') as f:
                episodes = json.load(f)
        except Exception:
            episodes = []

    filtered_episodes = [e for e in episodes if e.get('id') != 'the-wrap-grand-final']
    filtered_episodes.append(metadata)
    filtered_episodes.sort(key=lambda e: e.get('date', ''), reverse=True)

    with open(episodes_path, 'w', encoding='utf-8') as f:
        json.dump(filtered_episodes, f, indent=2)

    print('Updated src/data/theWrapEpisodes.json with Grand Final Wrap episode!')


if __name__ == '__main__':
    synthesize_grand_final_wrap()
