/* Holds a CPython interpreter with one program. JavaScript starts it once, then
 * calls the program's entry function with arguments in marshal format. */
#include <Python.h>
#include <emscripten.h>
#include <marshal.h>

/* These come from program.c, which link.py writes. */
extern const char pyshake_module[];
extern const char pyshake_function[];

enum kind { BYTES, TEXT, ERROR };

static PyObject *function;
static PyObject *result; /* bytes */

/* Text for JavaScript, which can have half of a surrogate pair. */
static PyObject *encode(PyObject *text) {
    PyObject *bytes = text ? PyUnicode_AsEncodedString(text, "utf-8", "surrogatepass") : NULL;
    PyErr_Clear();
    return bytes ? bytes : PyBytes_FromString("?");
}

/* Turn the current exception into three lines or more: the functions it passed
 * through, an empty line, then its type and its message. */
static enum kind keep_error(void) {
    PyObject *error = PyErr_GetRaisedException();
    PyObject *lines = PyBytes_FromString("");
    PyObject *trace = PyException_GetTraceback(error);
    for (PyTracebackObject *item = (PyTracebackObject *)trace; item; item = item->tb_next) {
        PyCodeObject *code = PyFrame_GetCode(item->tb_frame);
        PyObject *line = PyUnicode_FromFormat("  %U: %U\n", code->co_filename, code->co_qualname);
        PyBytes_ConcatAndDel(&lines, encode(line));
        Py_XDECREF(line);
        Py_DECREF(code);
    }
    Py_XDECREF(trace);
    PyBytes_ConcatAndDel(&lines, PyBytes_FromString("\n"));
    PyObject *name = PyType_GetName(Py_TYPE(error));
    PyBytes_ConcatAndDel(&lines, encode(name));
    PyBytes_ConcatAndDel(&lines, PyBytes_FromString("\n"));
    PyObject *message = PyObject_Str(error);
    PyBytes_ConcatAndDel(&lines, encode(message));
    Py_XDECREF(name);
    Py_XDECREF(message);
    Py_DECREF(error);
    Py_XSETREF(result, lines);
    return ERROR;
}

static int check(PyStatus status) {
    if (!PyStatus_Exception(status)) {
        return 1;
    }
    const char *text = status.err_msg ? status.err_msg : "Python failed to start";
    fprintf(stderr, "%s\n", text);
    return 0;
}

/* Register the Python modules in ``bundle``, which must stay in memory.
 * bundle.py describes its layout. */
static void add_modules(const unsigned char *bundle) {
    int count;
    memcpy(&count, bundle, 4);
    bundle += 4;
    struct _frozen *modules = calloc(count + 1, sizeof(struct _frozen));
    for (int i = 0; i < count; i++) {
        modules[i].name = (const char *)bundle;
        bundle += strlen(modules[i].name) + 1;
        memcpy(&modules[i].size, bundle, 4);
        if (modules[i].size < 0) {
            modules[i].size = -modules[i].size;
            modules[i].is_package = 1;
        }
        modules[i].code = bundle + 4;
        bundle += 4 + modules[i].size;
    }
    PyImport_FrozenModules = modules;
}

/* Start Python with the modules in ``bundle``. Returns BYTES on success. */
EMSCRIPTEN_KEEPALIVE enum kind start_python(const unsigned char *bundle) {
    add_modules(bundle);
    PyPreConfig preconfig;
    PyPreConfig_InitIsolatedConfig(&preconfig);
    preconfig.utf8_mode = 1;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 0;
    config.pathconfig_warnings = 0;
    config.module_search_paths_set = 1;
    /* The same start every time, so that measuring it once is enough. */
    config.use_hash_seed = 1;
    config.hash_seed = 0;
    if (!check(Py_PreInitialize(&preconfig)) || !check(Py_InitializeFromConfig(&config))) {
        return ERROR;
    }
    PyConfig_Clear(&config);
    PyObject *module = PyImport_ImportModule(pyshake_module);
    if (module) {
        function = PyObject_GetAttrString(module, pyshake_function);
        Py_DECREF(module);
    }
    return function ? BYTES : keep_error();
}

/* Call the entry function. ``data`` has a dict with its arguments. */
EMSCRIPTEN_KEEPALIVE enum kind call(const char *data, Py_ssize_t size) {
    PyObject *arguments = PyMarshal_ReadObjectFromString(data, size);
    PyObject *empty = PyTuple_New(0);
    PyObject *value = arguments ? PyObject_Call(function, empty, arguments) : NULL;
    Py_DECREF(empty);
    Py_XDECREF(arguments);
    if (!value) {
        return keep_error();
    }
    if (PyUnicode_CheckExact(value)) {
        Py_XSETREF(result, encode(value));
        Py_DECREF(value);
        return TEXT;
    }
    if (!PyBytes_CheckExact(value)) {
        PyErr_Format(PyExc_TypeError, "%s() must return bytes or str, not %T",
                     pyshake_function, value);
        Py_DECREF(value);
        return keep_error();
    }
    Py_XSETREF(result, value);
    return BYTES;
}

EMSCRIPTEN_KEEPALIVE const char *result_data(void) { return PyBytes_AS_STRING(result); }
EMSCRIPTEN_KEEPALIVE Py_ssize_t result_size(void) { return PyBytes_GET_SIZE(result); }
