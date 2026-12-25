"""The Academy roadmap map and its page: stations, tracks, badges and the side panel.

One map for the Hub's Roadmaps page and for a module's own Academy window. ``RoadmapsView`` is the
whole page (a picker, the map, the side panel); ``RoadmapMap`` is the map alone. Both draw an
``InstalledRoadmap`` (``karcytics_sdk.academy.installed``) and say which station the learner wants
to open with ``station_requested(module id, kind, node id)``; the host decides what opening means.
"""
