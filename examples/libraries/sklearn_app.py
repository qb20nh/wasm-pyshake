"""Sorting, predicting and grouping points, with scikit-learn."""

import json

import numpy as np
from hypothesis import strategies as st
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import accuracy_score, r2_score
from sklearn.model_selection import train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from wasm_pyshake import entry

NUMBER = st.integers(-80, 80).map(lambda n: n / 8)
KINDS = ["line", "logistic", "forest", "neighbours", "vectors", "groups", "directions"]


@entry(points=st.lists(st.tuples(NUMBER, NUMBER), min_size=12, max_size=30), kind=st.sampled_from(KINDS))
def learn(points, kind):
    x = np.array(points)
    y = (np.arange(len(x)) % 2 + (x[:, 0] > 0)) % 2
    y[:4] = [0, 1, 0, 1]
    if kind == "line":
        target = x @ [2.0, -1.0] + y
        model = LinearRegression().fit(x, target)
        return json.dumps([model.coef_.round(6).tolist(), round(r2_score(target, model.predict(x)), 6) if np.ptp(target) else 1.0])
    if kind == "groups":
        model = KMeans(n_clusters=2, n_init=2, random_state=0).fit(x)
        return json.dumps([model.labels_.tolist(), round(model.inertia_, 6)])
    if kind == "directions":
        model = PCA(n_components=2).fit(x)
        return json.dumps(model.explained_variance_.round(6).tolist())
    model = {
        "logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression()),
        "forest": lambda: RandomForestClassifier(n_estimators=5, random_state=0),
        "neighbours": lambda: KNeighborsClassifier(n_neighbors=3),
        "vectors": lambda: SVC(),
    }[kind]()
    train, test, known, wanted = train_test_split(x, y, test_size=0.25, random_state=0, stratify=y)
    guess = model.fit(train, known).predict(test)
    return json.dumps([guess.tolist(), accuracy_score(wanted, guess)])
