// Speech in and out, using what the browser already has. Nothing is sent to our server but text.

const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
export const canListen = Boolean(Recognition);
export const canSpeak = "speechSynthesis" in window;

// Calls onText with what was heard so far; resolves with the final text ("" if nothing was heard).
export function listen(onText) {
  const recognition = new Recognition();
  recognition.lang = "en-IN"; // Indian English also catches Hinglish written in Latin letters
  recognition.interimResults = true;
  let heard = "";
  const done = new Promise((resolve, reject) => {
    recognition.onresult = (e) => {
      heard = [...e.results].map((r) => r[0].transcript).join("");
      onText(heard);
    };
    recognition.onend = () => resolve(heard);
    recognition.onerror = (e) => (e.error === "no-speech" ? resolve("") : reject(new Error("The microphone is blocked or unavailable")));
  });
  recognition.start();
  return { done, stop: () => recognition.stop() };
}

export function speak(text) {
  speechSynthesis.cancel();
  const line = new SpeechSynthesisUtterance(text.replaceAll("**", "").replaceAll("₹", "rupees "));
  line.lang = "en-IN";
  speechSynthesis.speak(line);
}
export const hush = () => canSpeak && speechSynthesis.cancel();
