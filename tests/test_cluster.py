import numpy as np

from dubgame.analyze import cluster


def voices(sims):
    """由相似度矩陣反推出一組向量。"""
    w, v = np.linalg.eigh(np.array(sims, float))
    return list(v * np.sqrt(np.clip(w, 0, None)))


def matrix(labels, same, other):
    return [[1 if i == j else same if a == b else other for j, b in enumerate(labels)] for i, a in enumerate(labels)]


def test_one_emotional_person_stays_one_role():
    assert set(cluster(voices(matrix("aaaaaaa", 0.36, 0)))) == {0}


def test_different_people_are_separated():
    assert cluster(voices(matrix("ababcba", 0.45, 0.12))) == [0, 1, 0, 1, 2, 1, 0]


def test_similar_but_steady_ai_voices_are_separated():
    assert cluster(voices(matrix("abababa", 0.75, 0.48))) == [0, 1, 0, 1, 0, 1, 0]
