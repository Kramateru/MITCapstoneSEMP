FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash espeak ffmpeg libespeak1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./requirements.txt
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Kitten TTS 2 Pico (local neural voice). --no-deps keeps torch out of the image;
# backend/services/kitten_tts.py replaces the torch-only part with espeak-ng.
RUN pip install --no-cache-dir --no-deps kittenml==0.9.9 \
    && pip install --no-cache-dir onnxruntime numpy huggingface_hub "misaki==0.9.4" addict regex \
       spacy num2words phonemizer espeakng_loader \
       https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
    && python -c "from huggingface_hub import snapshot_download as d; d('KittenML/kitten-tts-2-pico', allow_patterns=['config.json','vocab.json','kitten_tts_2_pico_en.onnx','voices_en.npz','g2p/*','g2p/**'])" \
    # Empty misaki's low-confidence "silver" lexicon (~65 MB RAM); those words fall back to CMUdict, then espeak-ng.
    && python -c "import misaki, pathlib; (pathlib.Path(misaki.__file__).parent / 'data' / 'us_silver.json').write_text('{}')"
# Models are baked in above; never reach Hugging Face at runtime.
ENV HF_HUB_OFFLINE=1

COPY . /app
RUN chmod +x ./scripts/start-backend.sh

# Allow build-time declaration of the exposed port (default 8000).
ARG PORT=8000
EXPOSE ${PORT}

CMD ["bash", "./scripts/start-backend.sh"]
