from wasm_pyshake.recipes import names_in_c


def test_names_in_c_finds_lookups_but_not_messages():
    text = '''
        PyObject_GetAttrString(module, "size");
        call_typing_func_object("_generic_init_subclass", args, 2);
        PyImport_ImportModule("typing"); PyImport_ImportModuleAttrString("collections.abc", "Mapping");
        PyObject_GetAttr(self, &_Py_ID(__orig_bases__));
        PyErr_SetString(PyExc_ValueError, "wrong");
    '''
    names = names_in_c(text)
    assert names == {"size", "_generic_init_subclass", "typing", "collections.abc", "Mapping", "__orig_bases__"}


def test_names_in_calls_with_other_calls_inside():
    assert names_in_c('PyObject_CallMethodOneArg(copyreg, &_Py_ID(_slotnames), cls); PyObject_GetAttrString(a, "b");') == {"_slotnames", "b"}
