"""Graph-model, analyse (volgorde + feedback) en compilatie naar het MCU-programma. Geen GUI-afhankelijkheden.

Geheugenmodel van de MCU: een pool van woorden (4 bytes) die de editor indeelt. Het begin is een rij float32-cellen: elke box heeft
een eigen cel (0..out_cells-1); toestand en gedeelde constanten krijgen de hoogste vrije cellen. Daarachter plaatst de editor de
DaisySP-objecten (met de groottes die de MCU in PONG meldt) en de buffers, in het snelle deel (intern RAM) of het grote (SDRAM).
Een ingang is een celadres: een draad wijst naar de uitgangscel van de bron, een losse ingang naar een gedeelde
constante-cel (waarde uit het argument of de standaardwaarde). Toestand van nodes (slide, counter, ...) zit in
cellen aan de bovenkant van de ruimte (eerst out_cells..cells-1, daarna ook ongebruikte boxcellen). Een `Device` houdt bij welke cellen waarvoor in gebruik zijn, zodat een
herhaalde compilatie alleen verschillen hoeft te sturen en de toestand van ongewijzigde nodes blijft bestaan.

Dit bestand verzamelt alleen; de code staat in: nodespec.py (nodetypes en argumenten), graph.py (Graph, analyse, flatten,
subpatches), device.py (Device: de pool en de berichten), devcompile.py (de compilatie in stappen), adopt.py (Device: overnemen
van de MCU), devcommon.py (wat die delen), patchpack.py (de patch in de meta-ruimte). Importeer gerust uit compiler: alles is hier ook te vinden.
"""
# herexport: wat naar de deelmodules verhuisde is ook hier te importeren
from graph import (cell_fid, macro_sub, new_sub, Analysis, _tarjan, MIDI_OUTS, plan_blocks, Graph, FLAT_BASE, flatten, INSTANCE_KEYS, sub_name,
    rename_name, walk_patchers, def_key, copy_def, share_subpatches, Compiled)
from nodespec import (cells_dict, grid_cell, grid_cells, grid_shape, is_level, TYPES, LOOKUP, COMMENT, LOOP, EXPR, PARAM, IF, IF_SKIP, IF_HOLD, LOOKUP_MAX, BANK_MAX, LOOKUP_NODE, BANK,
    SYSEX_MAX, SYSEX_TEXT, SYSTEM_CONSTS, MAX_LOOP, LOOP_MUL, is_expr, _BIN, eval_expr, subst_expr, arg_value, port_name, BIND,
    TMP_GET, TMP_PUT, ZS, DELAY_RD, DELAY_WR, DELAY_ID, ZB_RD, ZB_WR, ZB_WORDS, ZB_IDS, DELAY_LATE, delay_late, LIM, IO,
    GraphError, lookup, to_raw, from_raw, VALUE_WIDGETS, const_value, LEARN_WIDGETS, BIND_SRC, LEARN_KINDS_OF, NO_NUM, midi_bind,
    slider_limits, widget_limits, is_dsp, CTRL_SOURCES, CTRL_PURE, base_name, control_rate, holds_value, BUF_MAX, NBUF, FAST_OBJ,
    MAXCH, mc_role, split_args, strs_error, buf_mode, mc_channels, macro_error, bank_size, port_nr, ports_of,
    number_ports, port_problem, n_inputs_of, filled_inputs, visible_inputs, clear_arg, drop_wired_args, n_outlets_of, n_outs,
    mc_args_error, arg_slots, max_args, arg_names, count_error, count_max, box_cells, GRID_OUT, GRID_IN, CHANGE_SKIP, IDLE_SKIP, grid_place, grid_index, grid_words, renumber_cells)
from devcommon import _State, _addr, OB, OB_NONE, OB_ISLAND, TMP_ADDR, NTMP, _enc_len, _size_txt
from device import Device, build_mc_table
from patchpack import PATCH_MAGIC, PATCH_OFF, VREF, patch_offset, walk_fids, with_params, pack_patch, unpack_patch
from adopt import DeviceAdopt

