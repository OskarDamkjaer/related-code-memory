/*
 * extents.c — `codebase-memory-mcp extents`: source extents around a line.
 *
 * codegraph patch (not upstream). The graph stores a call site as file and
 * line. To show the source of a site, the caller needs the statement, block
 * and method around it. Those are not stored: this command parses the file
 * with tree-sitter when asked and looks them up.
 *
 * stdin, one request per line, tab separated:
 *     <path> <line> [<callee name> [<window> [<ctor: 0|1>]]]
 * stdout, one answer per request, tab separated, lines are 1-based, 0 = none:
 *     <status> <line> <stmt_first> <stmt_last> <block_first> <block_last>
 *     <method_first> <method_last> <calls in statement>
 *
 * status: `call`  a call of <callee name> is on <line>
 *         `moved` no such call on the line, the nearest one within <window>
 *                 lines was taken; <line> in the answer is where it is
 *         `line`  no call matched (or no name given); extents are those of
 *                 the first token on the line
 *         `none`  file unreadable, language not supported, line out of range
 *
 * Java, Kotlin, Scala and Rust.
 */
#include "cli/extents.h"
#include "cbm.h"
#include "lang_specs.h"
#include "discover/discover.h"
#include "tree_sitter/api.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { EXT_LINE_CAP = 8192, EXT_MAX_FILE = 16 * 1024 * 1024, EXT_NAME_CAP = 256 };

typedef struct {
    CBMLanguage lang;
    /* a node whose parent is one of these is a statement */
    const char *const *containers;
    /* containers at type level: a statement directly in one has no block */
    const char *const *type_containers;
    /* a node of one of these types is a statement wherever it is */
    const char *const *stmt_types;
    bool stmt_suffix; /* types ending in _statement are statements */
    /* children of a statement that are bodies: the statement text shown stops there */
    const char *const *bodies;
    const char *const *methods;
    const char *const *calls;
    const char *const *ctor_calls; /* this(...) / super(...) */
} ext_lang_t;

static const char *const JAVA_CONTAINERS[] = {"block",
                                              "constructor_body",
                                              "switch_block_statement_group",
                                              "class_body",
                                              "interface_body",
                                              "enum_body",
                                              "enum_body_declarations",
                                              "annotation_type_body",
                                              "program",
                                              NULL};
static const char *const JAVA_TYPE_CONTAINERS[] = {"class_body",
                                                   "interface_body",
                                                   "enum_body",
                                                   "enum_body_declarations",
                                                   "annotation_type_body",
                                                   "program",
                                                   NULL};
static const char *const JAVA_STMTS[] = {"local_variable_declaration",
                                         "explicit_constructor_invocation", "switch_rule", NULL};
static const char *const JAVA_BODIES[] = {"block",          "switch_block",     "constructor_body",
                                          "catch_clause",   "finally_clause",   "class_body",
                                          "interface_body", "enum_body",        NULL};
static const char *const JAVA_METHODS[] = {"method_declaration", "constructor_declaration",
                                           "compact_constructor_declaration", "static_initializer",
                                           NULL};
static const char *const JAVA_CALLS[] = {"method_invocation", "object_creation_expression",
                                         "method_reference", NULL};
static const char *const JAVA_CTOR_CALLS[] = {"explicit_constructor_invocation", NULL};

static const char *const KOTLIN_CONTAINERS[] = {"statements",      "class_body",
                                                "enum_class_body", "control_structure_body",
                                                "source_file",     NULL};
static const char *const KOTLIN_TYPE_CONTAINERS[] = {"class_body", "enum_class_body",
                                                     "source_file", NULL};
static const char *const KOTLIN_STMTS[] = {NULL};
static const char *const KOTLIN_BODIES[] = {"control_structure_body", "function_body",
                                            "catch_block",            "finally_block",
                                            "class_body",             "enum_class_body",
                                            "when_entry",             NULL};
static const char *const KOTLIN_METHODS[] = {"function_declaration", "secondary_constructor",
                                             "anonymous_initializer", "getter", "setter", NULL};
static const char *const KOTLIN_CALLS[] = {"call_expression", "constructor_invocation",
                                           "callable_reference", NULL};
static const char *const KOTLIN_CTOR_CALLS[] = {"constructor_delegation_call", NULL};

static const char *const SCALA_CONTAINERS[] = {"block",         "indented_block",   "template_body",
                                               "case_clause",   "compilation_unit", "enum_body",
                                               "with_template_body", NULL};
static const char *const SCALA_TYPE_CONTAINERS[] = {"template_body", "compilation_unit",
                                                    "enum_body", "with_template_body", NULL};
static const char *const SCALA_STMTS[] = {NULL};
static const char *const SCALA_BODIES[] = {"block",         "indented_block", "case_block",
                                           "template_body", NULL};
static const char *const SCALA_METHODS[] = {"function_definition", NULL};
static const char *const SCALA_CALLS[] = {"call_expression", "field_expression",
                                          "instance_expression", "infix_expression", NULL};
static const char *const SCALA_CTOR_CALLS[] = {NULL};

/* Rust: a call inside a macro invocation is not parsed (the arguments are a token
 * tree), so such a site answers `line`. */
static const char *const RUST_CONTAINERS[] = {"block", "source_file", "declaration_list",
                                              "match_block", NULL};
static const char *const RUST_TYPE_CONTAINERS[] = {"source_file", "declaration_list",
                                                   "field_declaration_list",
                                                   "enum_variant_list", NULL};
static const char *const RUST_STMTS[] = {"let_declaration", "match_arm", "field_declaration",
                                         "enum_variant", NULL};
static const char *const RUST_BODIES[] = {"block", "declaration_list", "match_block",
                                          "field_declaration_list", "enum_variant_list", NULL};
static const char *const RUST_METHODS[] = {"function_item", "function_signature_item", NULL};
static const char *const RUST_CALLS[] = {"call_expression", "macro_invocation",
                                         "struct_expression", NULL};
static const char *const RUST_CTOR_CALLS[] = {NULL};

static const ext_lang_t EXT_LANGS[] = {
    {CBM_LANG_RUST, RUST_CONTAINERS, RUST_TYPE_CONTAINERS, RUST_STMTS, true, RUST_BODIES,
     RUST_METHODS, RUST_CALLS, RUST_CTOR_CALLS},
    {CBM_LANG_JAVA, JAVA_CONTAINERS, JAVA_TYPE_CONTAINERS, JAVA_STMTS, true, JAVA_BODIES,
     JAVA_METHODS, JAVA_CALLS, JAVA_CTOR_CALLS},
    {CBM_LANG_KOTLIN, KOTLIN_CONTAINERS, KOTLIN_TYPE_CONTAINERS, KOTLIN_STMTS, false,
     KOTLIN_BODIES, KOTLIN_METHODS, KOTLIN_CALLS, KOTLIN_CTOR_CALLS},
    {CBM_LANG_SCALA, SCALA_CONTAINERS, SCALA_TYPE_CONTAINERS, SCALA_STMTS, false, SCALA_BODIES,
     SCALA_METHODS, SCALA_CALLS, SCALA_CTOR_CALLS},
};

static bool in_set(const char *const *set, const char *type) {
    for (; set && *set; set++) {
        if (strcmp(*set, type) == 0) {
            return true;
        }
    }
    return false;
}

static bool has_suffix(const char *s, const char *suffix) {
    size_t n = strlen(s);
    size_t m = strlen(suffix);
    return n >= m && strcmp(s + n - m, suffix) == 0;
}

static bool is_statement(const ext_lang_t *l, TSNode node) {
    if (!ts_node_is_named(node)) {
        return false; /* a `}` is not a statement */
    }
    const char *type = ts_node_type(node);
    if (in_set(l->stmt_types, type) || (l->stmt_suffix && has_suffix(type, "_statement"))) {
        return true;
    }
    TSNode parent = ts_node_parent(node);
    return !ts_node_is_null(parent) && in_set(l->containers, ts_node_type(parent));
}

/* The identifier a call names: `c` in `a.b.c(x)`, `T` in `new p.T<X>(x)`. */
static TSNode callee_leaf(TSNode node) {
    static const char *const fields[] = {"name",     "operator", "field", "function",
                                         "type",     "macro",    NULL};
    static const char *const skip[] = {"arguments",      "argument_list", "type_arguments",
                                       "call_suffix",    "class_body",    "value_arguments",
                                       "annotated_lambda", "template_body", "annotation",
                                       "marker_annotation", "modifiers", "token_tree",
                                       "field_initializer_list", NULL};
    for (int depth = 0; depth < 64 && ts_node_named_child_count(node) > 0; depth++) {
        TSNode next = {0};
        bool found = false;
        for (const char *const *f = fields; *f && !found; f++) {
            TSNode c = ts_node_child_by_field_name(node, *f, (uint32_t)strlen(*f));
            if (!ts_node_is_null(c)) {
                next = c;
                found = true;
            }
        }
        for (uint32_t i = ts_node_named_child_count(node); !found && i > 0; i--) {
            TSNode c = ts_node_named_child(node, i - 1);
            if (!in_set(skip, ts_node_type(c))) {
                next = c;
                found = true;
            }
        }
        if (!found) {
            break;
        }
        node = next;
    }
    return node;
}

typedef struct {
    TSNode node;
    uint32_t row;      /* row of the callee identifier */
    uint32_t node_row; /* row where the call expression starts */
    uint32_t col;
    uint32_t name_byte;
} ext_cand_t;

typedef struct {
    ext_cand_t *items;
    size_t count;
    size_t cap;
} ext_cands_t;

static void cands_push(ext_cands_t *cs, ext_cand_t c) {
    for (size_t i = 0; i < cs->count; i++) {
        if (cs->items[i].name_byte == c.name_byte) {
            return; /* `f` in call_expression(field_expression(.. f)) once */
        }
    }
    if (cs->count == cs->cap) {
        size_t cap = cs->cap ? cs->cap * 2 : 32;
        ext_cand_t *items = realloc(cs->items, cap * sizeof(*items));
        if (!items) {
            return;
        }
        cs->items = items;
        cs->cap = cap;
    }
    cs->items[cs->count++] = c;
}

static bool node_text_is(TSNode node, const char *src, const char *name) {
    uint32_t a = ts_node_start_byte(node);
    uint32_t b = ts_node_end_byte(node);
    size_t n = strlen(name);
    /* Scala and Kotlin allow `name` in backticks */
    if (b - a == n + 2 && src[a] == '`') {
        a++;
        b--;
    }
    return b - a == n && memcmp(src + a, name, n) == 0;
}

static void collect_calls(const ext_lang_t *l, TSNode root, const char *src, const char *name,
                          bool ctor, ext_cands_t *out) {
    TSTreeCursor cur = ts_tree_cursor_new(root);
    for (;;) {
        TSNode node = ts_tree_cursor_current_node(&cur);
        const char *type = ts_node_type(node);
        if (ts_node_is_named(node)) {
            bool hit = false;
            TSNode leaf = node;
            if (in_set(l->calls, type)) {
                leaf = callee_leaf(node);
                hit = node_text_is(leaf, src, name);
            } else if (ctor && in_set(l->ctor_calls, type)) {
                hit = true;
            }
            if (hit) {
                ext_cand_t c = {node, ts_node_start_point(leaf).row, ts_node_start_point(node).row,
                                ts_node_start_point(leaf).column, ts_node_start_byte(leaf)};
                cands_push(out, c);
            }
        }
        if (ts_tree_cursor_goto_first_child(&cur)) {
            continue;
        }
        while (!ts_tree_cursor_goto_next_sibling(&cur)) {
            if (!ts_tree_cursor_goto_parent(&cur)) {
                ts_tree_cursor_delete(&cur);
                return;
            }
        }
    }
}

typedef struct {
    char *path;
    char *src;
    uint32_t len;
    uint32_t rows;
    TSTree *tree;
    const ext_lang_t *lang;
} ext_file_t;

static void file_close(ext_file_t *f) {
    if (f->tree) {
        ts_tree_delete(f->tree);
    }
    free(f->src);
    free(f->path);
    memset(f, 0, sizeof(*f));
}

static bool file_open(ext_file_t *f, TSParser *parser, const char *path) {
    if (f->path && strcmp(f->path, path) == 0) {
        return f->tree != NULL;
    }
    file_close(f);
    f->path = strdup(path);
    const char *base = strrchr(path, '/');
    CBMLanguage lang = cbm_language_for_filename(base ? base + 1 : path);
    for (size_t i = 0; i < sizeof(EXT_LANGS) / sizeof(EXT_LANGS[0]); i++) {
        if (EXT_LANGS[i].lang == lang) {
            f->lang = &EXT_LANGS[i];
        }
    }
    const TSLanguage *ts_lang = f->lang ? cbm_ts_language(lang) : NULL;
    if (!ts_lang) {
        return false;
    }
    FILE *fp = fopen(path, "rb");
    if (!fp) {
        return false;
    }
    char *buf = NULL;
    long size = -1;
    if (fseek(fp, 0, SEEK_END) == 0) {
        size = ftell(fp);
    }
    if (size >= 0 && size <= EXT_MAX_FILE && fseek(fp, 0, SEEK_SET) == 0) {
        buf = malloc((size_t)size + 1);
    }
    if (buf && fread(buf, 1, (size_t)size, fp) != (size_t)size) {
        free(buf);
        buf = NULL;
    }
    (void)fclose(fp);
    if (!buf) {
        return false;
    }
    buf[size] = '\0';
    f->src = buf;
    f->len = (uint32_t)size;
    f->rows = 1;
    for (uint32_t i = 0; i < f->len; i++) {
        if (buf[i] == '\n') {
            f->rows++;
        }
    }
    if (!ts_parser_set_language(parser, ts_lang)) {
        return false;
    }
    f->tree = ts_parser_parse_string(parser, NULL, f->src, f->len);
    return f->tree != NULL;
}

/* First token on a row, for a request without a matching call. */
static TSNode node_at_row(const ext_file_t *f, uint32_t row) {
    uint32_t byte = 0;
    for (uint32_t r = 0; r < row && byte < f->len; byte++) {
        if (f->src[byte] == '\n') {
            r++;
        }
    }
    uint32_t col = 0;
    while (byte + col < f->len && (f->src[byte + col] == ' ' || f->src[byte + col] == '\t')) {
        col++;
    }
    TSPoint p = {row, col};
    return ts_node_descendant_for_point_range(ts_tree_root_node(f->tree), p, p);
}

typedef struct {
    uint32_t stmt_first, stmt_last, block_first, block_last, method_first, method_last;
} ext_result_t;

static void extents_of(const ext_lang_t *l, TSNode site, ext_result_t *r) {
    memset(r, 0, sizeof(*r));
    TSNode stmt = {0};
    bool have_stmt = false;
    bool have_block = false;
    for (TSNode n = site; !ts_node_is_null(n); n = ts_node_parent(n)) {
        const char *type = ts_node_type(n);
        if (!have_stmt && is_statement(l, n)) {
            stmt = n;
            have_stmt = true;
        } else if (have_stmt && !have_block && in_set(l->containers, type)) {
            have_block = true;
            if (!in_set(l->type_containers, type)) {
                /* Kotlin: `statements` starts at its first statement; the braces
                 * belong to the node around it */
                TSNode b = strcmp(type, "statements") == 0 ? ts_node_parent(n) : n;
                if (ts_node_is_null(b)) {
                    b = n;
                }
                r->block_first = ts_node_start_point(b).row + 1;
                r->block_last = ts_node_end_point(b).row + 1;
            }
        }
        if (in_set(l->methods, type)) {
            r->method_first = ts_node_start_point(n).row + 1;
            r->method_last = ts_node_end_point(n).row + 1;
            break;
        }
    }
    if (!have_stmt) {
        r->stmt_first = r->stmt_last = ts_node_start_point(site).row + 1;
        return;
    }
    /* `if (call()) { ... }`: the statement shown is the header, not the body.
     * A body child after the site ends the text, one before it starts it. */
    uint32_t first = ts_node_start_point(stmt).row;
    uint32_t last = ts_node_end_point(stmt).row;
    uint32_t site_start = ts_node_start_byte(site);
    uint32_t site_end = ts_node_end_byte(site);
    uint32_t n = ts_node_child_count(stmt);
    for (uint32_t i = 0; i < n; i++) {
        TSNode c = ts_node_child(stmt, i);
        const char *type = ts_node_type(c);
        bool body = ts_node_is_named(c) &&
                    (in_set(l->bodies, type) || (l->stmt_suffix && has_suffix(type, "_statement")));
        if (!body) {
            continue;
        }
        if (ts_node_end_byte(c) <= site_start) {
            first = ts_node_end_point(c).row;
        } else if (ts_node_start_byte(c) >= site_end) {
            last = i > 0 ? ts_node_end_point(ts_node_child(stmt, i - 1)).row
                         : ts_node_start_point(c).row;
            if (last < ts_node_start_point(site).row) {
                last = ts_node_start_point(c).row;
            }
            break;
        }
    }
    r->stmt_first = first + 1;
    r->stmt_last = last + 1;
}

static void answer(const ext_file_t *f, uint32_t line, const char *name, uint32_t window,
                   bool ctor) {
    if (!f->tree || line == 0 || line > f->rows) {
        printf("none\t%u\t0\t0\t0\t0\t0\t0\t0\n", line);
        return;
    }
    const ext_lang_t *l = f->lang;
    uint32_t row = line - 1;
    ext_cands_t cands = {0};
    if (name && name[0]) {
        collect_calls(l, ts_tree_root_node(f->tree), f->src, name, ctor, &cands);
    }
    const ext_cand_t *best = NULL;
    const char *status = "line";
    for (size_t i = 0; i < cands.count; i++) { /* the callee identifier on the line */
        const ext_cand_t *c = &cands.items[i];
        if (c->row == row && (!best || c->col < best->col)) {
            best = c;
        }
    }
    for (size_t i = 0; i < cands.count && !best; i++) { /* the expression starts there */
        if (cands.items[i].node_row == row) {
            best = &cands.items[i];
        }
    }
    if (best) {
        status = "call";
    } else {
        uint32_t best_d = window + 1;
        for (size_t i = 0; i < cands.count; i++) {
            const ext_cand_t *c = &cands.items[i];
            uint32_t d = c->row > row ? c->row - row : row - c->row;
            if (d < best_d) {
                best = c;
                best_d = d;
            }
        }
        if (best) {
            status = "moved";
        }
    }
    TSNode site = best ? best->node : node_at_row(f, row);
    ext_result_t r;
    extents_of(l, site, &r);
    uint32_t calls = 0;
    for (size_t i = 0; i < cands.count; i++) {
        uint32_t cr = cands.items[i].row + 1;
        if (cr >= r.stmt_first && cr <= r.stmt_last) {
            calls++;
        }
    }
    printf("%s\t%u\t%u\t%u\t%u\t%u\t%u\t%u\t%u\n", status, best ? best->row + 1 : line,
           r.stmt_first, r.stmt_last, r.block_first, r.block_last, r.method_first, r.method_last,
           calls);
    free(cands.items);
}

int cbm_cmd_extents(int argc, char **argv) {
    (void)argc;
    (void)argv;
    TSParser *parser = ts_parser_new();
    if (!parser) {
        return 1;
    }
    ext_file_t file = {0};
    char line[EXT_LINE_CAP];
    while (fgets(line, sizeof(line), stdin)) {
        line[strcspn(line, "\r\n")] = '\0';
        if (!line[0]) {
            continue;
        }
        char *fields[5] = {0};
        int nf = 0;
        for (char *p = line; nf < 5; nf++) {
            fields[nf] = p;
            char *tab = strchr(p, '\t');
            if (!tab) {
                nf++;
                break;
            }
            *tab = '\0';
            p = tab + 1;
        }
        uint32_t ln = nf > 1 ? (uint32_t)strtoul(fields[1], NULL, 10) : 0;
        const char *name = nf > 2 ? fields[2] : "";
        uint32_t window = nf > 3 ? (uint32_t)strtoul(fields[3], NULL, 10) : 0;
        bool ctor = nf > 4 && fields[4][0] == '1';
        (void)file_open(&file, parser, fields[0]);
        answer(&file, ln, name, window, ctor);
    }
    (void)fflush(stdout);
    file_close(&file);
    ts_parser_delete(parser);
    return 0;
}
