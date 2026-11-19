"""
indexer — Phase 2d Viral Indexer: learn what makes clips go viral for a creator or niche.

    collect.py   find recent Shorts (creator channel + search) and score how viral each one is
    analyze.py   download each Short and measure its style (length, pace, hook, captions, layout)
    learn.py     compare viral vs normal clips; Claude writes a template layer + a playbook
    service.py   runs the whole thing and saves the results

Results:
    C:\\SamClipsData\\templates\\<kind>\\<name>.json   style layer used by the renderer
    C:\\SamClipsData\\playbooks\\<kind>\\<name>.md     "what goes viral" notes used when picking moments
    C:\\SamClipsData\\index\\<kind>_<name>\\<date>\\    raw data of the run (candidates, measurements, stats)
"""
