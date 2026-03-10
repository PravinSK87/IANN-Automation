import subprocess
import threading

def speak(text):

    def run():
        safe_text = text.replace('"', '')

        command = f'''
        Add-Type -AssemblyName System.Speech;
        $speak = New-Object System.Speech.Synthesis.SpeechSynthesizer;
        $speak.Rate = 0;
        $speak.Speak("{safe_text}");
        '''

        subprocess.run(
            ["powershell", "-Command", command],
            capture_output=True
        )
    run()
    #threading.Thread(target=run, daemon=True).start()