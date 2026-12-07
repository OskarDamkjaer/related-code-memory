#ifndef CBM_CLI_EXTENTS_H
#define CBM_CLI_EXTENTS_H

/* `extents` subcommand (codegraph patch): statement, block and method extents
 * around lines of a source file, parsed on demand. Protocol in extents.c. */
int cbm_cmd_extents(int argc, char **argv);

#endif
