"""The mohtips edit method (ported 1:1 from the user's skill "mohtips-tutorial-video-edit").

Steps (each can be re-run on its own, each later step uses the previous one's result):
  1 sync      envelope cross-correlation, global + windows, fine scan at jumps -> piecewise DSYNC; face track
  2 cut       180 s ASR chunks cut at quiet points, silencedetect -38 dB, 0.32 s pauses kept, rule CUTS,
              cut edges in energy troughs, 10 ms fades
  3 aicut     an AI that can listen writes the verbatim map of retakes/fillers, ambiguous spots re-timed
              with beam 5, every join listened to and fixed until all are OK
  4 enhance   the plan: intro (titles, b-roll), talk ranges, chapters, zooms, cards, vertical window, MG
              inserts, outro word times
  5 render    the skill's frame compositor in 600-frame chunks (only changed chunks re-render) + the
              audio.py mix + final QC (blackdetect, tail RMS, contact sheet)
"""
