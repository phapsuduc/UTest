"""Embedded C/C++ code as written in real projects (docs/ISSUES_XE_BLUETOOTH.md X-01..X-05):
headers and other modules sent with the code, stubs for the base SW, enum types and out
parameters."""
from pathlib import Path

import pytest

from app.validation import check_test_case, contract_errors
from core import schema as s
from runner.cpp_runner import CppRunner, _find_compiler

pytestmark = pytest.mark.skipif(_find_compiler("gcc") is None or _find_compiler("g++") is None,
                                reason="needs MinGW gcc/g++")

TYPES_H = """#ifndef TYPES_H
#define TYPES_H
#include <stdint.h>
#include <stdbool.h>
typedef enum { LENH_DUNG = 0, LENH_TIEN, LENH_LUI, LENH_KHONG_HOP_LE } lenh_t;
#endif
"""
LENH_H = '#include "types.h"\nlenh_t giai_ma(char c);\n'
LENH = {"c": """#include "lenh.h"
lenh_t giai_ma(char c) {
    return c == 'F' ? LENH_TIEN : c == 'B' ? LENH_LUI : c == 'S' ? LENH_DUNG : LENH_KHONG_HOP_LE;
}
"""}
LENH["cpp"] = LENH["c"]
BSW_H = """#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
uint16_t bsw_doc_adc(void);
#ifdef __cplusplus
}
#endif
"""
# The module under test: includes headers, calls another module and the base SW,
# takes an enum and writes through pointers.
APP = """#include "types.h"
#include "lenh.h"
#include "bsw.h"

void tinh_banh(lenh_t lenh, uint8_t pwm, int16_t *trai, int16_t *phai) {
    int16_t v = (int16_t)pwm;
    if (lenh == LENH_TIEN) { *trai = v; *phai = v; }
    else if (lenh == LENH_LUI) { *trai = -v; *phai = -v; }
    else { *trai = 0; *phai = 0; }
}

lenh_t lenh_tu_ky_tu(char c) { return giai_ma(c); }

bool chia_lenh(char c, lenh_t *lenh) { *lenh = giai_ma(c); return *lenh != LENH_KHONG_HOP_LE; }

uint16_t doc_nhiet(void) { return (uint16_t)(bsw_doc_adc() / 10u); }
"""
STUBS = '#include "bsw.h"\nuint16_t bsw_doc_adc(void) { return 4095; }\n'
FILES = {"types.h": TYPES_H, "lenh.h": LENH_H, "bsw.h": BSW_H}


def param(name, type_, **extra):
    return s.Param(name=name, type=type_, **extra)


def contract(language, stubs=STUBS) -> s.Contract:
    fn = s.FunctionSpec
    return s.Contract(module="app", status="locked", languages=[language], stubs=stubs, functions=[
        fn(name="tinh_banh", returns=s.Returns(type="void"), params=[
            param("lenh", "uint32", c_type="lenh_t"), param("pwm", "uint8"),
            param("trai", "int16", direction="out"), param("phai", "int16", direction="out")]),
        fn(name="lenh_tu_ky_tu", returns=s.Returns(type="uint32", c_type="lenh_t"),
           params=[param("c", "char")]),
        fn(name="chia_lenh", returns=s.Returns(type="bool"),
           params=[param("c", "char"), param("lenh", "uint32", direction="out", c_type="lenh_t")]),
        fn(name="doc_nhiet", returns=s.Returns(type="uint16"), params=[]),
    ])


def case(code, function, inputs, value):
    return s.TestCase(code=code, title=code, function=function, inputs=inputs,
                      expected=s.Expected(value=value))


CASES = [
    case("B1", "tinh_banh", [1, 200], {"trai": 200, "phai": 200}),
    case("B2", "tinh_banh", [2, 200], {"trai": -200, "phai": -200}),
    case("B3_SAI", "tinh_banh", [1, 100], {"trai": 100, "phai": 99}),
    case("L1", "lenh_tu_ky_tu", ["B"], 2),
    case("L2", "lenh_tu_ky_tu", ["x"], 3),
    case("C1", "chia_lenh", ["F"], {"return": True, "lenh": 1}),
    case("C2", "chia_lenh", ["?"], {"return": False, "lenh": 3}),
    case("N1", "doc_nhiet", [], 409),
]


def run(language, files, ct=None):
    files = {**FILES, f"lenh.{'c' if language == 'c' else 'cpp'}": LENH[language], **files}
    return CppRunner(language).run(APP, ct or contract(language), CASES, 5.0, files=files)


@pytest.mark.parametrize("language", ["c", "cpp"])
def test_project_files_stubs_enums_and_out_parameters(language):
    report = run(language, {})
    assert report.compile_ok, report.compile_output
    assert report.contract_ok, report.contract_errors
    got = {r.code: (r.status.value, r.actual) for r in report.results}
    assert got == {
        "B1": ("PASS", {"trai": 200, "phai": 200}),
        "B2": ("PASS", {"trai": -200, "phai": -200}),
        "B3_SAI": ("FAIL", {"trai": 100, "phai": 100}),
        "L1": ("PASS", 2), "L2": ("PASS", 3),
        "C1": ("PASS", {"return": True, "lenh": 1}),
        "C2": ("PASS", {"return": False, "lenh": 3}),
        "N1": ("PASS", 409),
    }


def test_coverage_builds_with_the_project_files():
    ct = contract("c")
    files = {**FILES, "lenh.c": LENH["c"]}
    report = CppRunner("c").run(APP, ct, CASES, 5.0, files=files)
    coverage = CppRunner("c").measure_coverage(APP, ct, CASES, report, 5.0, files=files)
    assert coverage.status.value == "measured", coverage.message
    assert coverage.lines_covered > 0


def test_without_the_header_the_build_says_which_file_is_missing():
    report = CppRunner("c").run(APP, contract("c"), CASES, 5.0)
    assert not report.compile_ok
    assert "types.h" in report.compile_output
    assert report.compile_output.startswith("Thiếu file types.h: nộp kèm")
    assert report.results[0].message == "Compile error: thiếu file types.h"


def test_without_stubs_the_base_sw_call_does_not_link():
    report = run("c", {}, contract("c", stubs=""))
    assert not report.compile_ok or not report.contract_ok
    assert "bsw_doc_adc" in report.compile_output


def test_a_wrong_enum_type_name_is_a_contract_mismatch():
    ct = contract("c")
    ct.functions[1].returns.c_type = "huong_t"
    report = run("c", {}, ct)
    assert not report.contract_ok
    assert report.contract_errors[0].startswith(
        "sai chữ ký hàm lenh_tu_ky_tu: trong code là lenh_t lenh_tu_ky_tu(char c), contract cần "
        "huong_t lenh_tu_ky_tu(char c).")


def test_extra_files_are_checked_like_the_code():
    # a module sent along may not replace what the test program itself uses
    report = run("c", {"evil.c": "#include <stddef.h>\nsize_t strlen(const char *s) { (void)s; return 0; }\n"})
    assert not report.compile_ok
    assert "strlen" in report.compile_output


# ------------------------------------------------------------- the sample project tree

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "xe_bluetooth" / "src"
# by header name: the tester does not know which folder the dev will choose
SAMPLE_STUBS = """#include "bsw_motor.h"
#include "bsw_bt.h"
void bsw_motor_dat(int16_t trai, int16_t phai) { (void)trai; (void)phai; }
bool bsw_bt_doc(char *c) { (void)c; return false; }
uint32_t bsw_thoi_gian_ms(void) { return 1000u; }
"""


@pytest.mark.parametrize("prefix", ["", "src/"])      # chosen folder: src, or the sketch
def test_sample_project_tree_builds_runs_and_is_measured(prefix):
    files = {prefix + path.relative_to(SAMPLE).as_posix(): path.read_text(encoding="utf-8")
             for path in SAMPLE.rglob("*") if path.is_file()}
    source = files[prefix + "Application/app_dieu_khien.cpp"]
    assert '"../Base/bsw_motor.h"' in source
    fn = s.FunctionSpec
    ct = s.Contract(module="app_dieu_khien", status="locked", languages=["cpp"],
                    stubs=SAMPLE_STUBS, functions=[
                        fn(name="app_tinh_banh", returns=s.Returns(type="void"), params=[
                            param("lenh", "uint32", c_type="lenh_t"), param("pwm", "uint8"),
                            param("trai", "int16", direction="out"),
                            param("phai", "int16", direction="out")]),
                        fn(name="app_chu_ky", returns=s.Returns(type="void"), params=[]),
                    ])
    cases = [case("T1", "app_tinh_banh", [3, 200], {"trai": 100, "phai": 200}),
             case("T2", "app_chu_ky", [], None)]
    runner = CppRunner("cpp")
    report = runner.run(source, ct, cases, 5.0, files=files)
    assert report.compile_ok and report.contract_ok, report.compile_output
    assert [r.status.value for r in report.results] == ["PASS", "PASS"], report.results
    coverage = runner.measure_coverage(source, ct, cases, report, 5.0, files=files)
    assert coverage.status.value == "measured", coverage.message
    assert coverage.lines_covered > 0


def test_a_contract_mismatch_is_still_found_with_the_code_in_a_sub_folder():
    files = {**{"Base/" + name: text for name, text in FILES.items()},
             "Application/app.c": APP}
    source = APP.replace('"types.h"', '"../Base/types.h"').replace(
        '"lenh.h"', '"../Base/lenh.h"').replace('"bsw.h"', '"../Base/bsw.h"').replace(
        "uint16_t doc_nhiet", "uint16_t doc_nhiet_khac")
    files["Application/lenh.c"] = LENH["c"].replace('"lenh.h"', '"../Base/lenh.h"')
    report = CppRunner("c").run(source, contract("c"), CASES, 5.0, files=files)
    assert not report.contract_ok, report.compile_output
    assert any("doc_nhiet" in e for e in report.contract_errors)


# ------------------------------------------------------------------------ validation

def test_out_parameters_and_c_types_are_validated():
    ct = contract("c")
    ct.languages = ["c", "python"]
    ct.functions[3].returns.c_type = "int"
    ct.functions[0].params[1].c_type = "1x"
    errors = " | ".join(contract_errors(ct))
    assert "tham số out chỉ dùng cho C/C++" in errors
    assert "kiểu C 'int' không hợp lệ" in errors
    assert "kiểu C '1x' không hợp lệ" in errors
    float_out = contract("c")
    float_out.functions[0].params[2] = param("trai", "string", direction="out")
    assert any("chỉ nhận kiểu số" in e for e in contract_errors(float_out))
    assert contract_errors(contract("c")) == []


def test_expected_of_a_function_with_out_parameters_is_an_object():
    ct = contract("c")
    good = case("B1", "tinh_banh", [1, 200], {"trai": 200, "phai": 200})
    assert check_test_case(good, ct) == ([], [])
    missing = case("B1", "tinh_banh", [1, 200], {"trai": 200})
    assert "trai, phai" in check_test_case(missing, ct)[0][0]
    too_many_inputs = case("B1", "tinh_banh", [1, 200, 0, 0], {"trai": 200, "phai": 200})
    assert "cần 2 đầu vào" in check_test_case(too_many_inputs, ct)[0][0]
    wrong_type = case("C1", "chia_lenh", ["F"], {"return": 1, "lenh": 1})
    assert "'return'" in check_test_case(wrong_type, ct)[0][0]


def test_an_enum_declared_as_a_plain_integer_names_both_types():
    ct = contract("cpp")
    ct.functions[1].returns.c_type = ""        # the code returns lenh_t, the contract uint32_t
    report = run("cpp", {}, ct)
    assert not report.contract_ok
    assert report.contract_errors == [
        "sai chữ ký hàm lenh_tu_ky_tu: trong code là lenh_t lenh_tu_ky_tu(char c), contract cần "
        'uint32_t lenh_tu_ky_tu(char c). Kiểu enum/typedef thì điền ô "Kiểu C" của contract '
        "đúng tên kiểu trong code"]


# X-06: a stateful void function is tested through a scenario function written in the stubs:
# it drives the fake base SW (time, Bluetooth bytes), runs the cycles and returns what the
# motor received. Nothing in UTest is special about it: the stubs are linked with the code.
SCENARIO_STUBS = r"""#include "bsw_motor.h"
#include "bsw_bt.h"
#include "app_dieu_khien.h"
static const char *g_bt = "";
static uint32_t g_ms = 0;
static int16_t g_trai = 0, g_phai = 0;
void bsw_motor_dat(int16_t trai, int16_t phai) { g_trai = trai; g_phai = phai; }
bool bsw_bt_doc(char *c) { if (!*g_bt) return false; *c = *g_bt++; return true; }
uint32_t bsw_thoi_gian_ms(void) { return g_ms; }

void kb_chu_ky(char muc, char lenh, uint8_t so_chu_ky, int16_t *trai, int16_t *phai)
{
    static char buf[3];
    buf[0] = muc; buf[1] = lenh; buf[2] = 0;
    g_ms = 0; app_init(); g_bt = buf;
    for (uint8_t i = 0; i < so_chu_ky; i++) { app_chu_ky(); g_ms += 10; }
    *trai = g_trai; *phai = g_phai;
}
"""


def test_a_stateful_void_function_is_tested_through_a_scenario_in_the_stubs():
    files = {path.relative_to(SAMPLE).as_posix(): path.read_text(encoding="utf-8")
             for path in SAMPLE.rglob("*") if path.is_file()}
    fn = s.FunctionSpec
    ct = s.Contract(module="app_dieu_khien", status="locked", languages=["cpp"],
                    stubs=SCENARIO_STUBS, functions=[
                        fn(name="kb_chu_ky", returns=s.Returns(type="void"), params=[
                            param("muc", "char"), param("lenh", "char"),
                            param("so_chu_ky", "uint8"),
                            param("trai", "int16", direction="out"),
                            param("phai", "int16", direction="out")])])
    cases = [case("TANG_TOC", "kb_chu_ky", ["9", "F", 1], {"trai": 15, "phai": 15}),
             case("DU_TOC", "kb_chu_ky", ["9", "F", 30], {"trai": 255, "phai": 255}),
             # no command for 500 ms: the car stops, slowing 15 per cycle
             case("MAT_TIN_HIEU", "kb_chu_ky", ["9", "F", 60], {"trai": 120, "phai": 120}),
             case("DA_DUNG", "kb_chu_ky", ["9", "F", 80], {"trai": 0, "phai": 0})]
    report = CppRunner("cpp").run(files["Application/app_dieu_khien.cpp"], ct, cases, 5.0,
                                  files=files)
    assert report.compile_ok and report.contract_ok, report.compile_output
    assert [r.status.value for r in report.results] == ["PASS"] * 4, report.results
