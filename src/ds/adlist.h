#ifndef ADLIST_H
#define ADLIST_H

typedef struct ListNode {
    struct ListNode *previous;
    struct ListNode *next;
    void *value;
} ListNode;

typedef struct ListIterator {
    ListNode *next;
    int direction;
} ListIterator;

typedef struct List {
    ListNode *head;
    ListNode *tail;
    void *(*duplicate)(void *pointer);
    void (*free)(void *pointer);
    int (*match)(void *pointer, void *key);
    unsigned long len;
} List;

enum { LIST_START_HEAD = 0, LIST_START_TAIL = 1 };

static inline unsigned long list_length(const List *list) {
    return list->len;
}

static inline ListNode *list_get_first_node(const List *list) {
    return list->head;
}

static inline ListNode *list_get_last_node(const List *list) {
    return list->tail;
}

static inline ListNode *list_get_previous_node(const ListNode *node) {
    return node->previous;
}

static inline ListNode *list_get_next_node(const ListNode *node) {
    return node->next;
}

static inline void *list_get_node_value(const ListNode *node) {
    return node->value;
}

static inline void list_set_duplicate(List *list, void *(*duplicate)(void *pointer)) {
    list->duplicate = duplicate;
}

static inline void list_set_free(List *list, void (*free_function)(void *pointer)) {
    list->free = free_function;
}

static inline void list_set_match(List *list, int (*match)(void *pointer, void *key)) {
    list->match = match;
}

static inline void *(*list_get_duplicate(const List *list))(void *) {
    return list->duplicate;
}

static inline void (*list_get_free(const List *list))(void *) {
    return list->free;
}

static inline int (*list_get_match(const List *list))(void *, void *) {
    return list->match;
}

List *list_create(void);
void list_release(List *list);
void list_empty(List *list);

List *list_add_node_to_head(List *list, void *value);
List *list_add_node_to_tail(List *list, void *value);
List *list_insert_node(List *list, ListNode *existing_node, void *value, int insert_after);
void list_delete_node(List *list, ListNode *node);

ListIterator *list_get_iterator(List *list, int direction);
ListNode *list_iterator_next(ListIterator *iterator);
void list_release_iterator(ListIterator *iterator);
void list_rewind(List *list, ListIterator *iterator);
void list_rewind_to_tail(List *list, ListIterator *iterator);

List *list_duplicate(List *original);
ListNode *list_search_key(List *list, void *key);
ListNode *list_index(List *list, long index);

void list_rotate_tail_to_head(List *list);
void list_rotate_head_to_tail(List *list);
void list_join(List *list, List *other);

#endif
