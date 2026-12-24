#include "ds/adlist.h"

#include <limits.h>

#include "memory/zmalloc.h"

List *list_create(void) {
    List *list = zmalloc(sizeof(List));
    if (list == NULL) {
        return NULL;
    }
    list->head = NULL;
    list->tail = NULL;
    list->len = 0;
    list->duplicate = NULL;
    list->free = NULL;
    list->match = NULL;
    return list;
}

void list_empty(List *list) {
    if (list == NULL) {
        return;
    }
    ListNode *node = list->head;
    while (node != NULL) {
        ListNode *next_node = node->next;
        if (list->free != NULL) {
            list->free(node->value);
        }
        zfree(node);
        node = next_node;
    }
    list->head = NULL;
    list->tail = NULL;
    list->len = 0;
}

void list_release(List *list) {
    if (list == NULL) {
        return;
    }
    list_empty(list);
    zfree(list);
}

List *list_add_node_to_head(List *list, void *value) {
    if (list == NULL) {
        return NULL;
    }
    ListNode *node = zmalloc(sizeof(ListNode));
    if (node == NULL) {
        return NULL;
    }
    node->value = value;
    node->previous = NULL;
    node->next = list->head;
    if (list->head != NULL) {
        list->head->previous = node;
    } else {
        list->tail = node;
    }
    list->head = node;
    list->len++;
    return list;
}

List *list_add_node_to_tail(List *list, void *value) {
    if (list == NULL) {
        return NULL;
    }
    ListNode *node = zmalloc(sizeof(ListNode));
    if (node == NULL) {
        return NULL;
    }
    node->value = value;
    node->next = NULL;
    node->previous = list->tail;
    if (list->tail != NULL) {
        list->tail->next = node;
    } else {
        list->head = node;
    }
    list->tail = node;
    list->len++;
    return list;
}

List *list_insert_node(List *list, ListNode *existing_node, void *value, int insert_after) {
    if (list == NULL || existing_node == NULL) {
        return NULL;
    }
    ListNode *node = zmalloc(sizeof(ListNode));
    if (node == NULL) {
        return NULL;
    }
    node->value = value;
    if (insert_after) {
        node->previous = existing_node;
        node->next = existing_node->next;
        if (node->next != NULL) {
            node->next->previous = node;
        } else {
            list->tail = node;
        }
        existing_node->next = node;
    } else {
        node->next = existing_node;
        node->previous = existing_node->previous;
        if (node->previous != NULL) {
            node->previous->next = node;
        } else {
            list->head = node;
        }
        existing_node->previous = node;
    }
    list->len++;
    return list;
}

void list_delete_node(List *list, ListNode *node) {
    if (list == NULL || node == NULL) {
        return;
    }
    if (node->previous != NULL) {
        node->previous->next = node->next;
    } else {
        list->head = node->next;
    }
    if (node->next != NULL) {
        node->next->previous = node->previous;
    } else {
        list->tail = node->previous;
    }
    if (list->free != NULL) {
        list->free(node->value);
    }
    zfree(node);
    list->len--;
}

ListIterator *list_get_iterator(List *list, int direction) {
    if (list == NULL) {
        return NULL;
    }
    ListIterator *iterator = zmalloc(sizeof(ListIterator));
    if (iterator == NULL) {
        return NULL;
    }
    iterator->next = (direction == LIST_START_HEAD) ? list->head : list->tail;
    iterator->direction = direction;
    return iterator;
}

ListNode *list_iterator_next(ListIterator *iterator) {
    if (iterator == NULL) {
        return NULL;
    }
    ListNode *current = iterator->next;
    if (current == NULL) {
        return NULL;
    }
    if (iterator->direction == LIST_START_HEAD) {
        iterator->next = current->next;
    } else {
        iterator->next = current->previous;
    }
    return current;
}

void list_release_iterator(ListIterator *iterator) {
    if (iterator == NULL) {
        return;
    }
    zfree(iterator);
}

void list_rewind(List *list, ListIterator *iterator) {
    if (list == NULL || iterator == NULL) {
        return;
    }
    iterator->next = list->head;
    iterator->direction = LIST_START_HEAD;
}

void list_rewind_to_tail(List *list, ListIterator *iterator) {
    if (list == NULL || iterator == NULL) {
        return;
    }
    iterator->next = list->tail;
    iterator->direction = LIST_START_TAIL;
}

static void list_release_partial_copy(List *copy, int values_owned) {
    ListNode *node = copy->head;
    while (node != NULL) {
        ListNode *next_node = node->next;
        if (values_owned && copy->free != NULL) {
            copy->free(node->value);
        }
        zfree(node);
        node = next_node;
    }
    zfree(copy);
}

List *list_duplicate(List *original) {
    if (original == NULL) {
        return NULL;
    }
    List *copy = list_create();
    if (copy == NULL) {
        return NULL;
    }
    copy->duplicate = original->duplicate;
    copy->free = original->free;
    copy->match = original->match;
    ListIterator iterator;
    list_rewind(original, &iterator);
    ListNode *node;
    while ((node = list_iterator_next(&iterator)) != NULL) {
        void *value = node->value;
        if (copy->duplicate != NULL) {
            value = copy->duplicate(node->value);
            if (value == NULL) {
                list_release_partial_copy(copy, 1);
                return NULL;
            }
        }
        if (list_add_node_to_tail(copy, value) == NULL) {
            const int values_owned = copy->duplicate != NULL;
            /* 孤儿值由钩子产出且未入表，按契约需单独归还；共享值不归副本所有。 */
            if (values_owned && copy->free != NULL) {
                copy->free(value);
            }
            list_release_partial_copy(copy, values_owned);
            return NULL;
        }
    }
    return copy;
}

ListNode *list_search_key(List *list, void *key) {
    if (list == NULL) {
        return NULL;
    }
    ListIterator iterator;
    list_rewind(list, &iterator);
    ListNode *node;
    while ((node = list_iterator_next(&iterator)) != NULL) {
        if (list->match != NULL) {
            if (list->match(node->value, key)) {
                return node;
            }
        } else if (node->value == key) {
            return node;
        }
    }
    return NULL;
}

ListNode *list_index(List *list, long index) {
    if (list == NULL) {
        return NULL;
    }
    int backward = 0;
    if (index < 0) {
        if (index == LONG_MIN) {
            return NULL;
        }
        index = (-index) - 1;
        backward = 1;
    }
    ListNode *node = backward ? list->tail : list->head;
    while (index > 0 && node != NULL) {
        node = backward ? node->previous : node->next;
        index--;
    }
    return node;
}

void list_rotate_tail_to_head(List *list) {
    if (list == NULL || list->len <= 1) {
        return;
    }
    ListNode *tail = list->tail;
    list->tail = tail->previous;
    list->tail->next = NULL;
    tail->previous = NULL;
    tail->next = list->head;
    list->head->previous = tail;
    list->head = tail;
}

void list_rotate_head_to_tail(List *list) {
    if (list == NULL || list->len <= 1) {
        return;
    }
    ListNode *head = list->head;
    list->head = head->next;
    list->head->previous = NULL;
    head->next = NULL;
    head->previous = list->tail;
    list->tail->next = head;
    list->tail = head;
}

void list_join(List *list, List *other) {
    if (list == NULL || other == NULL) {
        return;
    }
    if (other->head != NULL) {
        if (list->head == NULL) {
            list->head = other->head;
            list->tail = other->tail;
        } else {
            list->tail->next = other->head;
            other->head->previous = list->tail;
            list->tail = other->tail;
        }
        list->len += other->len;
    }
    other->head = NULL;
    other->tail = NULL;
    other->len = 0;
}
