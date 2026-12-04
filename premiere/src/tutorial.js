// The walkthrough behind the panel's "Tutorial" button (also shown once on first launch). The phone app has the
// same story from the phone's side (apple/Remote/TutorialView.swift). Keep the two in step.
const PAGES = [
  { title: "Welcome to StyleCut", icon: "✦",
    body: "You edit one song by hand. StyleCut learns how you cut it and builds the other songs the same way. You stay the director: it only repeats choices you made." },
  { title: "Record on your phone", icon: "●",
    body: "In StyleCut Remote, add your songs and camera setups right on the Record tab. Record setup by setup (selfie camera, a countdown, only the part of a song you need, and keep or retake each take); the phone tells you when to move the camera. Takes arrive on this Mac by themselves." },
  { title: "1 · Bring in your footage", icon: "1",
    body: "Open the production folder and press Import. Clips land in bins by song and camera setup, already lined up with the music." },
  { title: "2 · Teach your style", icon: "2",
    body: "Edit one song by hand. That's your master. Open it, press “Use open sequence as master”, and mark clips that repeat in every song. You can also record while you edit so StyleCut sees how you work, not only the result. Then check “What I learned”: mark each choice “my style” or “not my style”, here or on your phone with a short clip of each moment." },
  { title: "3 · Make the other songs", icon: "3",
    body: "One button builds a new, editable sequence for every other song, on the beat and with the same look. Adaptive (default) follows each song's own sections and beats; Strict keeps your master's exact cut times. Not sure? “Compare on phone” shows a rough cut of each first. Your master is never touched, and anything StyleCut wasn't sure about is listed for you." },
  { title: "4 · Approve on your phone", icon: "4",
    body: "Each new edit goes to your phone as a short preview. “Approve export” saves the full video into the production's Exports folder. “Needs changes” sends your note back here." },
  { title: "More tools", icon: "⋯",
    body: "Everything else (sync, music, takes per song, diagnostics) is under “More tools” at the bottom, in one menu. You only need it to fine-tune. Press Tutorial at the top any time to see this again." },
];

module.exports = { PAGES };
