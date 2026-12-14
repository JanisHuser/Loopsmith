---
description: Attack how the app handles input it does not expect.
---
THIS HUNT IS ABOUT ROBUSTNESS: input a real user or client could send that breaks the app.
- empty, missing, very long, of the wrong type, unicode, control characters, malformed JSON, a half-finished upload;
- input after which the app no longer answers, loses data or stays broken after a restart;
- input that is wrong and is accepted, so that a wrong value is stored or computed.

Other kinds of defects are hunted by others at the same app: stay with this one. When the app has no place where
it could occur, say so and finish at once.
