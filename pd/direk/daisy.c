/* [direk/daisy]: proef (Direk, platform Daisy). Zet je dit object in een patcher, dan geldt die patcher (met alles erin) als patch voor de Daisy:
   elk object dat niet op de lijst staat wordt vervangen door een leeg object met dezelfde tekst, zoals Pd doet als een object
   niet bestaat. plugdata (en Pd) tekenen dat met een rode rand. Draden naar zo'n object blijven bestaan: Pd maakt bij een
   leeg object zelf de in- en uitgangen aan die een draad nodig heeft.

   Proef: de lijst staat vast in deze code, er is geen undo-stap, en weghalen van [direk/daisy] zet de objecten niet terug
   (dat gebeurt bij het opnieuw openen van de patch zonder [direk/daisy]).

   Het controleren gebeurt in een eigen thread, niet in de klok van Pd: plugdata laat Pd (en dus zijn klok) alleen lopen
   zolang het audioapparaat draait. De thread neemt sys_lock(); in plugdata is dat zijn eigen audio-lock (setup_lock in
   plugdata-pd), dezelfde die de editor van plugdata neemt, dus de patch wordt nooit tegelijk gelezen en veranderd.
   plugdata draait Pd met instanties per thread (PDINSTANCE): de thread kiest eerst de instantie van het object
   (pd_setinstance, alleen in zo'n Pd aanwezig, daarom tijdens het draaien opgezocht).

   Weghalen of sluiten: daisy_free draait met de lock en zet alleen stop = 1 (wachten op de thread zou vastlopen, want die
   wacht op dezelfde lock). De thread ziet dat zodra hij de lock heeft, raakt de patch niet meer aan en ruimt het
   gedeelde deel zelf op. */
#include <string.h>
#include <stdlib.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#include <unistd.h>
#include <dlfcn.h>
#endif
#include "m_pd.h"
#include "m_imp.h"
#include "g_canvas.h"

/* wel geexporteerd door pd.dll, niet in elke g_canvas.h gedeclareerd */
EXTERN int glist_getindex(t_glist *x, t_gobj *y);

#define POLL_MS 100
#define MAXCONN 256

static t_class *daisy_class;
static t_class *broken_class;               /* text_class van Pd (niet geexporteerd): gehaald uit een tijdelijk commentaar */

/* De objecten die de Daisy (in deze proef) kent: de getypte naam (eerste woord van de box). */
static const char *allowed[] = {
    "direk/daisy", "daisy",
    "pd", "inlet", "outlet", "inlet~", "outlet~", "block~", "switch~",
    "osc~", "phasor~", "noise~", "+~", "-~", "*~", "/~", "clip~", "wrap~", "abs~", "min~", "max~",
    "lop~", "hip~", "bp~", "vcf~", "delwrite~", "delread~", "delread4~", "vd~",
    "dac~", "adc~", "sig~", "snapshot~", "line~", "mtof~", "ftom~",
    "+", "-", "*", "/", "mod", "%", "div", "min", "max", "clip", "abs", "mtof", "ftom", "==", "!=", "<", ">", "<=", ">=",
    "&&", "||", "&", "|", "<<", ">>", "moses", "spigot", "change",
    "f", "float", "i", "int", "t", "trigger", "b", "bang", "sel", "select", "route", "pack", "unpack", "line",
    "metro", "del", "delay", "loadbang", "s", "send", "r", "receive", "random",
    "notein", "ctlin", "bendin", "noteout", "ctlout",
    "hsl", "vsl", "hslider", "vslider", "tgl", "toggle", "bng", "nbx", "knob",
    0
};

/* Wat object en thread delen. Alleen aanraken met sys_lock(); de thread geeft het vrij nadat stop gezet is. */
typedef struct _shared {
    t_canvas *canvas;                       /* de patcher waarin het object staat: die gaat naar de Daisy */
    void *instance;                         /* de Pd-instantie (plugdata), of 0 in een Pd zonder instanties */
    int stop;                               /* 1: het object is weg, de thread stopt */
} t_shared;

typedef struct _daisy {
    t_object x_obj;
    t_shared *x_sh;
} t_daisy;

/* pd_getinstance/pd_setinstance bestaan alleen in een Pd met instanties (plugdata); in Pd vanilla ontbreken ze. */
typedef void *(*t_getinst)(void);
typedef void (*t_setinst)(void *);
static t_getinst get_instance;
static t_setinst set_instance;

static void *find_pd_func(const char *name)
{
#ifdef _WIN32
    HMODULE m = GetModuleHandleA("pd.dll");
    void *f = m ? (void *)GetProcAddress(m, name) : 0;
    if (!f) f = (void *)GetProcAddress(GetModuleHandleA(0), name);
    return f;
#else
    return dlsym(RTLD_DEFAULT, name);
#endif
}

typedef struct { t_object *src; int out; t_object *dst; int in; } t_conn;

static int is_allowed(t_symbol *s)
{
    for (const char **a = allowed; *a; a++)
        if (!strcmp(*a, s->s_name)) return 1;
    return 0;
}

/* Haal de klasse van een leeg object (text_class) op: maak een commentaar in de canvas en verwijder het meteen weer. */
static int find_broken_class(t_canvas *cv)
{
    if (broken_class) return 1;
    t_atom av[3];
    SETFLOAT(av, 0); SETFLOAT(av + 1, 0); SETSYMBOL(av + 2, gensym("direk"));
    pd_typedmess(&cv->gl_pd, gensym("text"), 3, av);
    t_gobj *last = cv->gl_list;
    while (last && last->g_next) last = last->g_next;
    if (!last) return 0;
    t_object *ob = pd_checkobject(&last->g_pd);
    if (ob && ob->te_type == T_TEXT) broken_class = pd_class(&last->g_pd);
    glist_delete(cv, last);
    return broken_class != 0;
}

/* Vervang ob door een leeg object met dezelfde tekst en dezelfde draden. */
static void make_broken(t_canvas *cv, t_object *ob, t_symbol *name)
{
    t_conn conns[MAXCONN];
    int n = 0;
    for (t_gobj *g = cv->gl_list; g; g = g->g_next) {
        t_object *src = pd_checkobject(&g->g_pd);
        if (!src) continue;
        int nout = obj_noutlets(src);
        for (int o = 0; o < nout; o++) {
            t_outlet *op;
            t_outconnect *c = obj_starttraverseoutlet(src, &op, o);
            while (c) {
                t_object *dst; t_inlet *ip; int in;
                c = obj_nexttraverseoutlet(c, &dst, &ip, &in);
                if ((src == ob || dst == ob) && n < MAXCONN) {
                    conns[n].src = src; conns[n].out = o; conns[n].dst = dst; conns[n].in = in; n++;
                }
            }
        }
    }

    t_object *x = (t_object *)pd_new(broken_class);
    x->te_binbuf = binbuf_duplicate(ob->te_binbuf);
    x->te_xpix = ob->te_xpix;
    x->te_ypix = ob->te_ypix;
    x->te_width = ob->te_width;
    x->te_type = T_OBJECT;
    glist_add(cv, &x->te_g);
    if (glist_isselected(cv, &ob->te_g)) glist_deselect(cv, &ob->te_g);
    glist_delete(cv, &ob->te_g);            /* ook de draden van ob */

    for (int i = 0; i < n; i++) {           /* draden terug via "connect": Pd maakt dan de in-/uitgangen van x aan */
        t_object *s = conns[i].src == ob ? x : conns[i].src;
        t_object *d = conns[i].dst == ob ? x : conns[i].dst;
        t_atom av[4];
        SETFLOAT(av, glist_getindex(cv, &s->te_g));
        SETFLOAT(av + 1, conns[i].out);
        SETFLOAT(av + 2, glist_getindex(cv, &d->te_g));
        SETFLOAT(av + 3, conns[i].in);
        pd_typedmess(&cv->gl_pd, gensym("connect"), 4, av);
    }
    pd_error(x, "direk/daisy: [%s] bestaat niet op de Daisy", name->s_name);

    /* plugdata tekent een patcher opnieuw als er een bericht als connect of disconnect naar de canvas gaat (Canvas::
       receiveMessage). Zonder draden is er geen connect, dus een disconnect die niets doet (geen object -1): in Pd vanilla
       verandert die niets. */
    t_atom none[4];
    for (int i = 0; i < 4; i++) SETFLOAT(none + i, -1);
    pd_typedmess(&cv->gl_pd, gensym("disconnect"), 4, none);
}

/* Loop door de patcher (en zijn subpatches en abstracties) en vervang wat niet mag. Na een vervanging begint de lijst
   opnieuw, want glist_delete haalt het object uit de lijst. */
static void scan(t_canvas *cv)
{
again:
    for (t_gobj *g = cv->gl_list; g; g = g->g_next) {
        if (pd_class(&g->g_pd) == canvas_class) {           /* subpatch of abstractie: kijk erin */
            scan((t_canvas *)g);
            continue;
        }
        t_object *ob = pd_checkobject(&g->g_pd);
        if (!ob || ob->te_type != T_OBJECT || pd_class(&g->g_pd) == broken_class) continue;
        if (!ob->te_binbuf || binbuf_getnatom(ob->te_binbuf) < 1) continue;
        t_atom *av = binbuf_getvec(ob->te_binbuf);
        if (av[0].a_type != A_SYMBOL || is_allowed(av[0].a_w.w_symbol)) continue;
        make_broken(cv, ob, av[0].a_w.w_symbol);
        goto again;
    }
}

static void sleep_ms(int ms)
{
#ifdef _WIN32
    Sleep(ms);
#else
    usleep(ms * 1000);
#endif
}

static void check(t_shared *sh)
{
    if (find_broken_class(sh->canvas)) scan(sh->canvas);
}

#ifdef _WIN32
static DWORD WINAPI worker(LPVOID arg)
#else
static void *worker(void *arg)
#endif
{
    t_shared *sh = (t_shared *)arg;
    for (;;) {
        sleep_ms(POLL_MS);
        if (set_instance && sh->instance) set_instance(sh->instance);
        sys_lock();
        if (sh->stop) {
            sys_unlock();
            free(sh);
            return 0;
        }
        check(sh);
        sys_unlock();
    }
}

static void daisy_bang(t_daisy *x)
{
    post("direk/daisy: toegestane objecten:");
    for (const char **a = allowed; *a; a++) post("  %s", *a);
}

static void *daisy_new(void)
{
    t_shared *sh = (t_shared *)calloc(1, sizeof(t_shared));
    if (!sh) return 0;
    sh->canvas = canvas_getcurrent();
    sh->instance = get_instance ? get_instance() : 0;
#ifdef _WIN32
    HANDLE h = CreateThread(0, 0, worker, sh, 0, 0);
    if (!h) { free(sh); pd_error(0, "direk/daisy: kan geen thread starten"); return 0; }
    CloseHandle(h);                         /* los: de thread ruimt zichzelf op */
#else
    pthread_t t;
    if (pthread_create(&t, 0, worker, sh)) { free(sh); pd_error(0, "direk/daisy: kan geen thread starten"); return 0; }
    pthread_detach(t);
#endif
    t_daisy *x = (t_daisy *)pd_new(daisy_class);
    x->x_sh = sh;
    return x;
}

static void daisy_free(t_daisy *x)
{
    x->x_sh->stop = 1;                      /* met de lock: de thread ziet het bij zijn volgende ronde */
}

#ifdef _WIN32
__declspec(dllexport)
#endif
void daisy_setup(void)          /* Pd laadt direk/daisy uit direk/daisy.dll; class_new maakt ook de naam direk/daisy */
{
    get_instance = (t_getinst)find_pd_func("pd_getinstance");
    set_instance = (t_setinst)find_pd_func("pd_setinstance");
    daisy_class = class_new(gensym("daisy"), (t_newmethod)daisy_new, (t_method)daisy_free, sizeof(t_daisy), 0, 0);
    class_addbang(daisy_class, daisy_bang);
}
