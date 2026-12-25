run() {
  cp jsonpatch.py /tmp/keep.py
  python - "$2" "$3" <<'PY'
import sys
s = open('jsonpatch.py', encoding='utf-8').read()
old, new = sys.argv[1:]
n = s.count(old)
print('  (%d replaced)' % n if n != 1 else '', end='')
open('jsonpatch.py', 'w', encoding='utf-8').write(s.replace(old, new))
PY
  python -m unittest tests.ConflictTests > /tmp/out.txt 2>&1
  printf '%s\t%s | %s\n' "$1" "$(tail -1 /tmp/out.txt)" "$(grep -E '^(FAIL|ERROR|AssertionError|TypeError|AttributeError)' /tmp/out.txt | cut -c1-150 | tr '\n' ';')"
  cp /tmp/keep.py jsonpatch.py
}
run 'no mutant' 'zzz-not-there' 'x'
run 'no insert' '                        subobj.insert(part, value)' '                        pass'
run 'no assignment' '                        subobj[part] = value' '                        pass'
run 'also with a journal' '                if journal is _NO_JOURNAL:' '                if True:'
run 'any other container' "                    elif isinstance(subobj, MutableMapping):" '                    else:'
run 'insert at the end' '                        subobj.insert(part, value)' '                        subobj.append(value)'
run 'only lists' '                    if isinstance(subobj, MutableSequence):' '                    if isinstance(subobj, list):'
run 'any error' '            except (JsonPatchException, JsonPointerException, IndexError):' '            except BaseException:'
run 'only patch errors' '            except (JsonPatchException, JsonPointerException, IndexError):' '            except JsonPatchException:'
run 'only pointer errors' '            except (JsonPatchException, JsonPointerException, IndexError):' '            except JsonPointerException:'
run 'no IndexError' '            except (JsonPatchException, JsonPointerException, IndexError):' '            except (JsonPatchException, JsonPointerException):'
run 'root instead of parent' '                        subobj[part] = value' '                        obj[part] = value'
