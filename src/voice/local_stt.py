import sounddevice as sd
import numpy as np
import scipy.io.wavfile as wav
from faster_whisper import WhisperModel
import tempfile
import os
import queue
import threading
import time

from streamlit import text

model = WhisperModel("base", device="cpu", compute_type="int8")

audio_queue = queue.Queue()

def audio_callback(indata, frames, time_info, status):
    audio_queue.put(indata.copy())

def listen_continuously():

    samplerate = 16000
    silence_threshold = 500
    silence_duration = 2  # seconds

    with sd.InputStream(
        samplerate=samplerate,
        channels=1,
        dtype="int16",
        callback=audio_callback
    ):
        #print("🎤 QA Copilot Listening...")

        buffer = []
        silence_counter = 0

        while True:

            audio_chunk = audio_queue.get()
            volume = np.abs(audio_chunk).mean()

            if volume > silence_threshold:
                buffer.append(audio_chunk)
                silence_counter = 0
            else:
                silence_counter += 1

            if silence_counter > silence_duration * 10 and buffer:
                audio_data = np.concatenate(buffer)

                #temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
                #wav.write(temp_file.name, samplerate, audio_data)
                import uuid

                file_name = os.path.join(
                    tempfile.gettempdir(),
                    f"voice_{uuid.uuid4().hex}.wav"
                    )

                wav.write(file_name, samplerate, audio_data)

                #segments, _ = model.transcribe(file_name)
                segments, info = model.transcribe( 
                    file_name,
                    language="nl",   # Force Dutch
                    beam_size=5
                    )

                text = ""
                for segment in segments:
                    text += segment.text

                #os.remove(temp_file.name)
                import time
                time.sleep(0.5)  # allow file release

                try:
                     os.remove(file_name)
                except PermissionError:
                    pass
                buffer = []

                return text.strip()