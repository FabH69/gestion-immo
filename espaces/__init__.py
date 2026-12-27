"""Espaces : chaque compte inscrit a ses propres données, dans un fichier de base à part.

- La base principale (db.sqlite3) garde les comptes, les sessions, la liste des espaces et qui en est membre,
  et les données de l'espace principal (celui de l'administrateur du site et des comptes qu'il a créés).
- Un compte membre d'un espace (Membre) travaille toujours dans le fichier de son espace : chaque page, chaque PDF,
  chaque fichier joint et chaque tâche de nuit y est aiguillé (voir aiguillage.py). Ses données ne sont jamais dans
  le fichier ouvert pour un autre espace, donc aucun écran ne peut les montrer à quelqu'un d'autre.
"""
