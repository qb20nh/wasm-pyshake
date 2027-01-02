/* Holds a CPython interpreter with one program. JavaScript starts it once, then
 * calls the program's entry function with arguments in marshal format. */
#include <Python.h>
#include <emscripten.h>
#include <marshal.h>
#include <unistd.h>

enum kind { BYTES, TEXT, ERROR };

static PyObject *function;
static const char *module_name, *function_name; /* of the entry function */
static PyObject *ran; /* what ran, while a build looks for that */
static const unsigned char *filter; /* of names that this build left out */
static char missing[256];           /* what a build without it needed */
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

static uint32_t hash(const unsigned char *name, uint32_t value) {
    while (*name) {
        value = (value ^ *name++) * 0x01000193;
    }
    return value;
}

/* Note what is missing, and stop. The build keeps this function whole. */
__attribute__((noinline, noreturn)) void pyshake_stop(const char *kind, const char *text) {
    char *end = missing + sizeof(missing) - 1, *to = missing;
    while (*kind && to < end) *to++ = *kind++;
    while (*text && to < end) *to++ = *text++;
    *to = 0;
    __builtin_trap();
}

/* Whether importlib asks. ``from a import b`` first looks for a name in ``a``,
 * and only then for a module. All such names are known and in the build. */
static int importing(void) {
    PyFrameObject *frame = PyEval_GetFrame();
    if (!frame) {
        return 1;
    }
    PyCodeObject *code = PyFrame_GetCode(frame);
    int result = PyUnicode_EqualToUTF8(code->co_name, "_handle_fromlist");
    Py_DECREF(code);
    return result;
}

/* 1 while ``import *`` looks for a name, and 2 if that was left out: see cpython.py. */
int pyshake_star;

/* Stop if ``name`` was left out, so that JavaScript can use the full build. The
 * program could otherwise go on without it. bundle.py makes the filter. */
void pyshake_missing(PyObject *name) {
    uint32_t bits, salt;
    memcpy(&bits, filter, 4);
    memcpy(&salt, filter + 4, 4);
    if (!bits || !PyUnicode_Check(name)) {
        return;
    }
    PyObject *error = PyErr_GetRaisedException();
    PyObject *bytes = encode(name);
    const unsigned char *text = (const unsigned char *)PyBytes_AS_STRING(bytes);
    uint32_t place = hash(text, 0x811C9DC5 + salt), step = hash(text, 0x01000193 + salt) | 1;
    int found = 1;
    for (int i = 0; i < 7 && found; i++, place += step) {
        found = filter[8 + place % bits / 8] >> (place % bits % 8) & 1;
    }
    if (pyshake_star == 1) {
        pyshake_star = found ? 2 : 0;
    } else if (found && ran) {
        /* Collect all of them, instead of stopping at the first. */
        if (!importing()) {
            PyDict_SetItem(ran, name, Py_None);
        }
    } else if (found && !importing()) {
        pyshake_stop("name ", (const char *)text);
    }
    Py_DECREF(bytes);
    PyErr_SetRaisedException(error);
}

/* All that is left of a Python function that no measurement ran. Some builds
 * pass the name of the function, as bytes. */
__attribute__((noinline)) PyObject *
pyshake_left_out(PyObject *self, PyObject *const *arguments, Py_ssize_t count) {
    pyshake_stop("function ", count ? ((PyBytesObject *)arguments[0])->ob_sval : "");
}
static PyMethodDef left_out_method = {
    "__left_out__", _PyCFunction_CAST(pyshake_left_out), METH_FASTCALL, NULL,
};

/* These stand for whole functions that no measurement ran. They are descriptors
 * like functions, so that classes treat them alike, and each is an object of its
 * own. Calling one, or asking it for anything that a function has, stops. */
typedef struct {
    PyObject_HEAD
    PyObject *name; /* bytes, or NULL */
} stand_in;

__attribute__((noreturn)) static void stop_at(PyObject *self) {
    PyObject *name = ((stand_in *)self)->name;
    pyshake_stop("function ", name ? ((PyBytesObject *)name)->ob_sval : "");
}
static PyObject *stand_in_call(PyObject *self, PyObject *arguments, PyObject *keywords) {
    stop_at(self);
}
static PyObject *stand_in_get(PyObject *self, PyObject *object, PyObject *type) {
    /* Only calling the method, or looking at its function, needs what was left out. */
    return object ? PyMethod_New(self, object) : Py_NewRef(self);
}
static PyObject *stand_in_attribute(PyObject *self, PyObject *name) {
    if (PyUnicode_EqualToUTF8(name, "__class__")) {
        return Py_NewRef((PyObject *)&PyFunction_Type);
    }
    PyObject *value = PyObject_GenericGetAttr(self, name);
    /* Every member of an abstract class is asked for this one. */
    if (!value && !PyUnicode_EqualToUTF8(name, "__isabstractmethod__")) {
        stop_at(self);
    }
    return value;
}
static int stand_in_set(PyObject *self, PyObject *name, PyObject *value) {
    stop_at(self);
}
static PyTypeObject stand_in_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "function",
    .tp_basicsize = sizeof(stand_in),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_call = stand_in_call,
    .tp_descr_get = stand_in_get,
    .tp_getattro = stand_in_attribute,
    .tp_setattro = stand_in_set,
};

/* A tuple with this many of them, or with one for each name in a tuple. */
static PyObject *make_stand_ins(PyObject *self, PyObject *names) {
    int named = PyTuple_Check(names);
    Py_ssize_t size = named ? PyTuple_GET_SIZE(names) : PyLong_AsSsize_t(names);
    PyObject *result = PyTuple_New(size);
    for (Py_ssize_t i = 0; i < size; i++) {
        stand_in *item = PyObject_New(stand_in, &stand_in_type);
        item->name = named ? Py_NewRef(PyTuple_GET_ITEM(names, i)) : NULL;
        PyTuple_SET_ITEM(result, i, (PyObject *)item);
    }
    return result;
}
static PyMethodDef stand_ins_method = {"__stand_ins__", make_stand_ins, METH_O, NULL};

/* The build puts this in the place of a docstring that no measurement read. */
static int is_left_out(PyObject *text) {
    return text && PyUnicode_CheckExact(text) && PyUnicode_GET_LENGTH(text) == 1 && PyUnicode_READ_CHAR(text, 0) == 0;
}

static void note_function(const char *kind, PyCodeObject *code) {
    PyObject *key = PyBytes_FromFormat("%s%s\t%s\t%d", kind, PyUnicode_AsUTF8(code->co_filename),
                                       PyUnicode_AsUTF8(code->co_name), code->co_firstlineno);
    PyDict_SetItem(ran, key, Py_None);
    Py_DECREF(key);
}

/* A program can look at a function without a call, which no stand-in allows. While a
 * build looks for what is used, note all those functions. */
static PyObject *note_get(PyObject *self, PyObject *name) {
    if (!PyUnicode_EqualToUTF8(name, "__class__") && !PyUnicode_EqualToUTF8(name, "__isabstractmethod__")) {
        note_function("@", (PyCodeObject *)PyFunction_GET_CODE(self));
    }
    return PyObject_GenericGetAttr(self, name);
}
static int note_set(PyObject *self, PyObject *name, PyObject *value) {
    note_function("@", (PyCodeObject *)PyFunction_GET_CODE(self));
    return PyObject_GenericSetAttr(self, name, value);
}

static PyObject *plain_docstring; /* the attribute that functions have for it */

static PyObject *get_docstring(PyObject *self, void *unused) {
    PyObject *value = Py_TYPE(plain_docstring)->tp_descr_get(plain_docstring, self, (PyObject *)Py_TYPE(self));
    /* While a build looks for what is read, note all of them. */
    int lost = is_left_out(value);
    if (!lost && (!ran || value == Py_None)) {
        return value;
    }
    PyFrameObject *frame = PyEval_GetFrame();
    if (frame) {
        PyCodeObject *caller = PyFrame_GetCode(frame);
        /* Other objects would give the mark to anyone who asks. */
        PyObject *copy = PyUnicode_EqualToUTF8(caller->co_name, "update_wrapper")
                         ? PyFrame_GetVarString(frame, "wrapper") : NULL;
        int copies = copy && PyFunction_Check(copy);
        PyErr_Clear();
        Py_XDECREF(copy);
        Py_DECREF(caller);
        if (copies) {
            return value; /* The copy stops as well, if anyone reads it. */
        }
    }
    /* It can be a copy from a function inside, which is the last one that lost its own. */
    PyObject *owner = self, *item = self;
    for (int depth = 0; item && PyFunction_Check(item) && depth < 100; depth++) {
        PyFunctionObject *function = (PyFunctionObject *)item;
        if (ran) {
            note_function("!", (PyCodeObject *)function->func_code);
        }
        if (is_left_out(function->func_doc)) {
            owner = item;
        }
        item = function->func_dict ? PyDict_GetItemString(function->func_dict, "__wrapped__") : NULL;
    }
    if (!ran) {
        PyCodeObject *code = (PyCodeObject *)((PyFunctionObject *)owner)->func_code;
        PyObject *what = PyBytes_FromFormat("%s\t%s\t%d", PyUnicode_AsUTF8(code->co_filename),
                                            PyUnicode_AsUTF8(code->co_name), code->co_firstlineno);
        pyshake_stop("docstring ", PyBytes_AS_STRING(what));
    }
    if (!lost) {
        return value;
    }
    Py_DECREF(value);
    Py_RETURN_NONE;
}

static int set_docstring(PyObject *self, PyObject *value, void *unused) {
    return Py_TYPE(plain_docstring)->tp_descr_set(plain_docstring, self, value);
}

static PyGetSetDef docstring_attribute = {"__doc__", get_docstring, set_docstring, NULL, NULL};

static void watch_docstrings(void) {
    PyObject *members = PyType_GetDict(&PyFunction_Type);
    plain_docstring = Py_NewRef(PyDict_GetItemString(members, "__doc__"));
    PyObject *own = PyDescr_NewGetSet(&PyFunction_Type, &docstring_attribute);
    PyDict_SetItemString(members, "__doc__", own);
    PyType_Modified(&PyFunction_Type);
    Py_DECREF(own);
    Py_DECREF(members);
}

EMSCRIPTEN_KEEPALIVE const char *missing_name(void) { return missing; }

/* The first address that the program has not used yet. */
EMSCRIPTEN_KEEPALIVE uintptr_t heap_end(void) { return (uintptr_t)sbrk(0); }

static int note_call(PyObject *unused, PyFrameObject *frame, int event, PyObject *argument) {
    if (event == PyTrace_CALL || event == PyTrace_LINE) {
        /* Equal code is not the same code, so go by its address. */
        PyCodeObject *code = PyFrame_GetCode(frame);
        int line = event == PyTrace_LINE ? PyFrame_GetLineNumber(frame) : 0;
        PyObject *key = PyLong_FromLongLong(((long long)(uintptr_t)code << 24) + line);
        if (!PyDict_Contains(ran, key)) {
            PyDict_SetItem(ran, key, (PyObject *)code);
        }
        Py_DECREF(key);
        Py_DECREF(code);
    }
    return 0;
}

/* Call this before start_python() to have functions_ran(). */
EMSCRIPTEN_KEEPALIVE void record_functions(void) { ran = Py_True; }

/* A line with module, name and first line of every function that ran, one with an
 * empty name for every line that ran, one with an exclamation mark and the same for
 * every docstring that was read, one with an at sign and the same for every function
 * whose attributes were used, and one with a question mark and a name for
 * every name that was missing. */
EMSCRIPTEN_KEEPALIVE enum kind functions_ran(void) {
    PyEval_SetTrace(NULL, NULL);
    PyObject *lines = PyBytes_FromString(""), *key, *value;
    Py_ssize_t position = 0;
    while (PyDict_Next(ran, &position, &key, &value)) {
        if (PyBytes_Check(key)) {
            PyBytes_ConcatAndDel(&lines, PyBytes_FromFormat("%s\n", PyBytes_AS_STRING(key)));
            continue;
        }
        if (value == Py_None) {
            PyBytes_ConcatAndDel(&lines, PyBytes_FromFormat("?%s\n", PyUnicode_AsUTF8(key)));
            continue;
        }
        PyCodeObject *code = (PyCodeObject *)value;
        int line = PyLong_AsLongLong(key) & 0xffffff;
        PyBytes_ConcatAndDel(&lines, PyBytes_FromFormat(
            "%s\t%s\t%d\n", PyUnicode_AsUTF8(code->co_filename),
            line ? "" : PyUnicode_AsUTF8(code->co_name), line ? line : code->co_firstlineno));
    }
    Py_XSETREF(result, lines);
    return TEXT;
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
    module_name = (const char *)bundle;
    function_name = module_name + strlen(module_name) + 1;
    bundle = (const unsigned char *)function_name + strlen(function_name) + 1;
    uint32_t bits;
    memcpy(&bits, bundle, 4);
    filter = bundle;
    bundle += 8 + (bits + 7) / 8;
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
    if (!check(Py_PreInitialize(&preconfig))) {
        return ERROR;
    }
    /* There are no files, but some modules look at these names when they load. */
    PyConfig_SetString(&config, &config.prefix, L"/");
    PyConfig_SetString(&config, &config.exec_prefix, L"/");
    PyConfig_SetString(&config, &config.base_prefix, L"/");
    PyConfig_SetString(&config, &config.base_exec_prefix, L"/");
    PyConfig_SetString(&config, &config.platlibdir, L"lib");
    PyConfig_SetString(&config, &config.executable, L"/python");
    PyConfig_SetString(&config, &config.base_executable, L"/python");
    if (!check(Py_InitializeFromConfig(&config))) {
        return ERROR;
    }
    PyConfig_Clear(&config);
    if (ran) {
        ran = PyDict_New();
    }
    PyObject *builtins = PyEval_GetFrameBuiltins();
    PyObject *method = PyCFunction_New(&left_out_method, NULL);
    PyDict_SetItemString(builtins, left_out_method.ml_name, method);
    Py_DECREF(method);
    PyType_Ready(&stand_in_type);
    watch_docstrings();
    if (ran) {
        PyFunction_Type.tp_getattro = note_get;
        PyFunction_Type.tp_setattro = note_set;
        PyType_Modified(&PyFunction_Type);
    }
    method = PyCFunction_New(&stand_ins_method, NULL);
    PyDict_SetItemString(builtins, stand_ins_method.ml_name, method);
    Py_DECREF(method);
    Py_DECREF(builtins);
    if (ran) {
        PyEval_SetTrace(note_call, NULL);
    }
    PyObject *module = PyImport_ImportModule(module_name);
    if (module) {
        function = PyObject_GetAttrString(module, function_name);
        Py_DECREF(module);
    }
    return function ? BYTES : keep_error();
}

/* Call the entry function. ``data`` has a dict with its arguments, and this frees it. */
EMSCRIPTEN_KEEPALIVE enum kind call(char *data, Py_ssize_t size) {
    PyObject *arguments = PyMarshal_ReadObjectFromString(data, size);
    free(data);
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
                     function_name, value);
        Py_DECREF(value);
        return keep_error();
    }
    Py_XSETREF(result, value);
    return BYTES;
}

/* A copy, because short strings are a part of the data of the program: exact builds
 * notice when C code reads data that is missing, but not when JavaScript does. It is good
 * until the next one. */
EMSCRIPTEN_KEEPALIVE const char *result_data(void) {
    static char *copy;
    Py_ssize_t size = PyBytes_GET_SIZE(result);
    free(copy);
    copy = malloc(size + 1);
    return memcpy(copy, PyBytes_AS_STRING(result), size);
}
EMSCRIPTEN_KEEPALIVE Py_ssize_t result_size(void) { return PyBytes_GET_SIZE(result); }
