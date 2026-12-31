"""scikit-learn, without threads."""

from __future__ import annotations

import shutil
from pathlib import Path

from wasm_pyshake.recipes import Recipe, meson, numpy
from wasm_pyshake.toolchain import Toolchain

VERSION = "1.10.0"
SKLEARN = (
    f"scikit-learn-{VERSION}",
    "e69db5781da26e02a7b626538ca35738036431239ca29b45ce7c37a9bdc2c219",
    "https://files.pythonhosted.org/packages/6a/da/b51443e5b14fa8958d7b48adf27efd7f81b6086a30531ba38b04d03d36ef/scikit_learn-1.10.0.tar.gz",
)
MODULES = """
    __check_build._check_build _cyutility _isotonic _loss._loss cluster._dbscan_inner
    cluster._hdbscan._linkage cluster._hdbscan._reachability cluster._hdbscan._tree
    cluster._hierarchical_fast cluster._k_means_common cluster._k_means_elkan
    cluster._k_means_lloyd cluster._k_means_minibatch datasets._svmlight_format_fast
    decomposition._cdnmf_fast decomposition._online_lda_fast ensemble._gradient_boosting
    ensemble._hist_gradient_boosting._binning
    ensemble._hist_gradient_boosting._gradient_boosting
    ensemble._hist_gradient_boosting._predictor ensemble._hist_gradient_boosting.common
    ensemble._hist_gradient_boosting.histogram ensemble._hist_gradient_boosting.splitting
    feature_extraction._hashing_fast linear_model._cd_fast linear_model._sag_fast
    linear_model._sgd_fast manifold._barnes_hut_tsne manifold._utils metrics._dist_metrics
    metrics._pairwise_distances_reduction._argkmin
    metrics._pairwise_distances_reduction._argkmin_classmode
    metrics._pairwise_distances_reduction._base
    metrics._pairwise_distances_reduction._datasets_pair
    metrics._pairwise_distances_reduction._middle_term_computer
    metrics._pairwise_distances_reduction._radius_neighbors
    metrics._pairwise_distances_reduction._radius_neighbors_classmode metrics._pairwise_fast
    metrics.cluster._expected_mutual_info_fast neighbors._ball_tree neighbors._kd_tree
    neighbors._partition_nodes neighbors._quad_tree preprocessing._csr_polynomial_expansion
    preprocessing._target_encoder_fast svm._liblinear svm._libsvm svm._libsvm_sparse
    svm._newrand tree._criterion tree._partitioner tree._splitter tree._tree tree._utils
    utils._bitset utils._cython_blas utils._fast_dict utils._isfinite utils._openmp_helpers
    utils._random utils._seq_dataset utils._sorting utils._typedefs utils._vector_sentinel
    utils._weight_vector utils.arrayfuncs utils.murmurhash utils.sparsefuncs_fast
"""


def compile_sklearn(toolchain: Toolchain, include: list[Path]) -> list[Path]:
    include = [*include, numpy.headers(toolchain, include)]
    return [meson.build(toolchain, "sklearn", toolchain.fetch(*SKLEARN), include, [], ("tests", "_test")) / "lib.a"]


def python_source(toolchain: Toolchain) -> Path:
    source = toolchain.fetch(*SKLEARN) / "sklearn"

    def copy(folder: Path) -> None:
        code = shutil.ignore_patterns("tests", "*.build", "*.pyx*", "*.pxd*", "*.tp", "src", "*.cpp", "*.h", "*.c")
        shutil.copytree(source, folder / "sklearn", ignore=code)

    return toolchain.cached("sklearn-source", [VERSION], copy)


RECIPE = Recipe(
    name="sklearn",
    modules=meson.starts("sklearn", MODULES),
    python=python_source,
    compile=compile_sklearn,
    link=numpy.RECIPE.link,
    needs=("scipy",),
)
