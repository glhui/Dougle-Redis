#ifndef ADLIST_H
#define ADLIST_H

typedef struct ListNode {
    struct ListNode *prev;
    struct ListNode *next;
    void *value;
} ListNode;

typedef struct ListIter {
    ListNode *next;
    int direction;
} ListIter;

typedef struct List {
    ListNode *head;
    ListNode *tail;
    void *(*dup)(void *ptr);
    void (*free)(void *ptr);
    int (*match)(void *ptr, void *key);
    unsigned long len;
} List;

enum { AL_START_HEAD = 0, AL_START_TAIL = 1 };

static inline unsigned long list_length(const List *l) {
    return l->len;
}

static inline ListNode *list_first(const List *l) {
    return l->head;
}

static inline ListNode *list_last(const List *l) {
    return l->tail;
}

static inline ListNode *list_prev_node(const ListNode *n) {
    return n->prev;
}

static inline ListNode *list_next_node(const ListNode *n) {
    return n->next;
}

static inline void *list_node_value(const ListNode *n) {
    return n->value;
}

static inline void list_set_dup(List *l, void *(*dup)(void *ptr)) {
    l->dup = dup;
}

static inline void list_set_free(List *l, void (*free)(void *ptr)) {
    l->free = free;
}

static inline void list_set_match(List *l, int (*match)(void *ptr, void *key)) {
    l->match = match;
}

static inline void *(*list_get_dup(const List *l))(void *) {
    return l->dup;
}

static inline void (*list_get_free(const List *l))(void *) {
    return l->free;
}

static inline int (*list_get_match(const List *l))(void *, void *) {
    return l->match;
}

List *list_create(void);
void list_release(List *l);
void list_empty(List *l);

List *list_add_node_head(List *l, void *value);
List *list_add_node_tail(List *l, void *value);
List *list_insert_node(List *l, ListNode *old_node, void *value, int after);
void list_del_node(List *l, ListNode *node);

ListIter *list_get_iterator(List *l, int direction);
ListNode *list_next(ListIter *iter);
void list_release_iterator(ListIter *iter);
void list_rewind(List *l, ListIter *li);
void list_rewind_tail(List *l, ListIter *li);

List *list_dup(List *orig);
ListNode *list_search_key(List *l, void *key);
ListNode *list_index(List *l, long index);

void list_rotate_tail_to_head(List *l);
void list_rotate_head_to_tail(List *l);
void list_join(List *l, List *o);

#endif
