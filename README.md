# Sound Lab

Learners record ten seconds of sound, and Claude Opus 5.5 works out what it can, posting its findings to the page as it goes. “Try harder” sends it back for another round. The reports from three recorded runs sit alongside, for learners who are waiting or would rather not record.

    docker compose up --build --wait      # in a hosted environment, on port 4000

To run it on a Mac without Docker, install `requirements.txt` with Python 3.12, download the two models as the Dockerfile does, then:

    cd app && SOUND_LAB_MODELS=/path/to/models uvicorn server:app --port 4000

It uses your own Claude Code login, and `sandbox-exec` keeps the agent's code off the network.

- `app/prompt.md`: what the agent is told, and `app/try-harder.md` for each extra round. `app/lab.py`: the helpers its Python can use. `app/agent.py`: its tools and time budget.
- `app/static/`: the page. Live runs and examples are drawn from the same stream of events, by `run.js`.
- `examples/<name>/`: `clip.wav`, `about.json` (the reveal), and the recorded run. To record a run again: `python app/agent.py examples/<name>`. It works on a copy in a folder with a neutral name, because the agent can see the folder's name.

`SOUND_LAB_MODEL`, `SOUND_LAB_SECONDS` (time budget) and `SOUND_LAB_EFFORT` change how it runs.
