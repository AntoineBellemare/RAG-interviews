# Synthetic example interviews

`synthetic-interviews/` holds eight fictional interviews for trying the application. They are generated test data, written by the local answer model (gemma4:26b) from the briefs in `synthetic-interviews/briefs.json`, and contain no research data.

They imitate WhisperX output: anonymous speaker labels (SPEAKER_00, SPEAKER_01…) in shuffled order, timestamps, segments of about 25 words, interviewer backchannels, and 2 or 3 speakers per interview. Lakota words appear in three spelling styles, chosen per interview, so the spelling features have something to work on:

| Style | Interviews | Example |
|---|---|---|
| Standard orthography | I-02, I-07 | Wakȟáŋ Tȟáŋka, čhaŋnúŋpa |
| Popular spelling without marks | I-01, I-03, I-05, I-08 | Wakan Tanka, chanunpa |
| Speech-recognition mishearings | I-04, I-06 | walking tanka, chanoopa |

The content stays on language: learning words, spelling systems, translation, pronunciation. It includes no descriptions of ceremonies.

To load them, start the app (it listens on port 8000), then run the command below in the app folder. It creates the project "Example (synthetic interviews)", uploads the eight interviews, sets the speaker roles, adds a demo lexicon, builds the search index and writes passage context with the answer model. Dragging the files onto the Library page works too.

```bash
uv run python examples/load_example.py
```

Regenerate (existing files are kept):

```bash
uv run python examples/generate_interviews.py
```
