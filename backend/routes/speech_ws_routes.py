"""Voice controller WebSocket: audio or text in, transcript, reply and optional TTS audio out.

Moved out of main.py; same path, `/ws/speech`.
"""

import asyncio
import json
import logging
import os

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.config_validation import resolve_gemini_api_key
from backend.services.speech_pipeline import SpeechPipelineController, SpeechPipelineError

logger = logging.getLogger(__name__)
router = APIRouter()

VOICE_PIPELINE_CONTROLLER = SpeechPipelineController()


@router.websocket("/ws/speech")
async def speech_endpoint(websocket: WebSocket):
    """WebSocket endpoint for the voice controller pipeline."""
    await websocket.accept()
    logger.info("Client connected to speech endpoint")

    try:
        await websocket.send_json(
            {
                "status": "ready",
                "pipeline": {
                    "stages": ["audio_in", "asr", "processing", "tts", "audio_out"],
                    "supports_audio_output": VOICE_PIPELINE_CONTROLLER.tts_engine.is_available(),
                    "processor_uses_gemini": bool(resolve_gemini_api_key(os.getenv)),
                },
            }
        )

        while True:
            data = await websocket.receive_text()

            try:
                message = json.loads(data)
            except json.JSONDecodeError:
                logger.error("Invalid JSON received")
                await websocket.send_json(
                    {"status": "error", "error": "Invalid JSON payload."}
                )
                continue

            message_type = str(message.get("type") or "").strip().lower()
            history = message.get("history")
            history_payload = history if isinstance(history, list) else None

            raw_context_hint = (
                message.get("context_hint")
                or message.get("context")
                or message.get("prompt")
            )
            context_hint = (
                raw_context_hint.strip()
                if isinstance(raw_context_hint, str) and raw_context_hint.strip()
                else None
            )
            voice_name = (
                message.get("voice_name")
                if isinstance(message.get("voice_name"), str)
                else None
            )
            user_dialect = (
                message.get("user_dialect")
                if isinstance(message.get("user_dialect"), str)
                else None
            )
            fallback_transcript = (
                message.get("fallback_transcript")
                if isinstance(message.get("fallback_transcript"), str)
                else None
            )
            synthesize = message.get("synthesize", True) is not False

            try:
                if message_type == "audio":
                    audio_data = message.get("audio")
                    if not isinstance(audio_data, str) or not audio_data.strip():
                        await websocket.send_json(
                            {
                                "status": "error",
                                "error": "Audio messages must include a base64 audio payload in 'audio'.",
                            }
                        )
                        continue

                    await websocket.send_json(
                        {"status": "processing", "stage": "asr"}
                    )
                    result = await asyncio.to_thread(
                        VOICE_PIPELINE_CONTROLLER.process_audio_turn,
                        encoded_audio=audio_data,
                        mime_type=(
                            message.get("mime_type")
                            if isinstance(message.get("mime_type"), str)
                            else "audio/webm"
                        ),
                        context_hint=context_hint,
                        history=history_payload,
                        synthesize=synthesize,
                        voice_name=voice_name,
                        fallback_transcript=fallback_transcript,
                        user_dialect=user_dialect,
                    )

                    await websocket.send_json(
                        {
                            "status": "response",
                            "transcript": result["transcript"],
                            "text": result["reply_text"],
                            "audio": result["audio_base64"],
                            "audio_mime_type": result["audio_mime_type"],
                            "pipeline": result["pipeline"],
                        }
                    )
                elif message_type == "text":
                    text = message.get("text")
                    if not isinstance(text, str) or not text.strip():
                        await websocket.send_json(
                            {
                                "status": "error",
                                "error": "Text messages must include a non-empty 'text' value.",
                            }
                        )
                        continue

                    await websocket.send_json(
                        {"status": "processing", "stage": "processing"}
                    )
                    result = await asyncio.to_thread(
                        VOICE_PIPELINE_CONTROLLER.process_text_turn,
                        text=text,
                        context_hint=context_hint,
                        history=history_payload,
                        synthesize=synthesize,
                        voice_name=voice_name,
                    )

                    await websocket.send_json(
                        {
                            "status": "response",
                            "transcript": result["transcript"],
                            "text": result["reply_text"],
                            "audio": result["audio_base64"],
                            "audio_mime_type": result["audio_mime_type"],
                            "pipeline": result["pipeline"],
                        }
                    )
                else:
                    await websocket.send_json(
                        {
                            "status": "error",
                            "error": "Unsupported message type. Use 'audio' or 'text'.",
                        }
                    )
            except SpeechPipelineError as exc:
                logger.warning("Speech pipeline error: %s", exc)
                await websocket.send_json({"status": "error", "error": str(exc)})

    except WebSocketDisconnect:
        logger.info("Client disconnected")

    except Exception as e:
        logger.error(f"WebSocket error: {str(e)}")
        try:
            await websocket.send_json({"status": "error", "error": str(e)})
        except:
            pass
