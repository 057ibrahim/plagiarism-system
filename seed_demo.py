"""Load demo data so you can see the reports immediately:   python seed_demo.py

Creates a department, a lecturer, 7 students, two assignments and sample submissions
in which four students share the same linked-list solution (renamed / reordered),
so the copying-pattern map has a group of more than two students to show.

Demo logins (password for everyone: password123)
  lecturer  EMP-001        student  CS-21B-45 ... CS-21B-70
"""
import os
import sys
import time
import uuid

from werkzeug.security import generate_password_hash

from app import create_app
from app.db import connect, now
from app.worker import worker

STARTER = '''class Node:
    def __init__(self, value):
        self.value = value
        self.next = None
'''

BASE = '''# {c1}
class {Node}:
    def __init__(self, {val}):
        self.{val} = {val}
        self.next = None


class {LL}:
    def __init__(self):
        self.head = None
        self.size = 0

    def {append}(self, {val}):
        {n} = {Node}({val})
        if self.head is None:
            self.head = {n}
        else:
            {cur} = self.head
            while {cur}.next is not None:
                {cur} = {cur}.next
            {cur}.next = {n}
        self.size += 1

    def {prepend}(self, {val}):
        {n} = {Node}({val})
        {n}.next = self.head
        self.head = {n}
        self.size += 1

    def {remove}(self, {val}):
        {cur} = self.head
        {prev} = None
        while {cur} is not None:
            if {cur}.{val} == {val}:
                if {prev} is None:
                    self.head = {cur}.next
                else:
                    {prev}.next = {cur}.next
                self.size -= 1
                return True
            {prev} = {cur}
            {cur} = {cur}.next
        return False

    def {reverse}(self):
        # {c2}
        {prev} = None
        {cur} = self.head
        while {cur} is not None:
            {nxt} = {cur}.next
            {cur}.next = {prev}
            {prev} = {cur}
            {cur} = {nxt}
        self.head = {prev}

    def {find}(self, {val}):
        {cur} = self.head
        {idx} = 0
        while {cur} is not None:
            if {cur}.{val} == {val}:
                return {idx}
            {cur} = {cur}.next
            {idx} += 1
        return -1

    def {to_list}(self):
        {out} = []
        {cur} = self.head
        while {cur} is not None:
            {out}.append({cur}.{val})
            {cur} = {cur}.next
        return {out}
'''

NAMES = {
    "sarah": dict(Node="Node", val="value", LL="LinkedList", append="append", prepend="prepend", remove="remove",
                  reverse="reverse", find="find", to_list="to_list", n="node", cur="current", prev="previous",
                  nxt="next_node", idx="index", out="items", c1="Singly linked list for Assignment 3",
                  c2="reverse the list in place"),
    "mike": dict(Node="ListNode", val="data", LL="SinglyList", append="add_last", prepend="add_first",
                 remove="delete", reverse="reverse_list", find="search", to_list="as_list", n="new", cur="ptr",
                 prev="last", nxt="following", idx="pos", out="result", c1="my linked list", c2="flip pointers"),
    "priya": dict(Node="Link", val="item", LL="Chain", append="push_back", prepend="push_front", remove="discard",
                  reverse="invert", find="locate", to_list="dump", n="fresh", cur="walker", prev="behind",
                  nxt="ahead", idx="count", out="acc", c1="Chain of links", c2="invert it"),
    "tomas": dict(Node="Cell", val="payload", LL="CellList", append="append", prepend="insert_front",
                  remove="remove", reverse="reverse", find="find", to_list="values", n="cell", cur="node",
                  prev="before", nxt="after", idx="i", out="lst", c1="Tomas list", c2="reverse"),
}

TOMAS_EXTRA = '''
    def length(self):
        return self.size

    def is_empty(self):
        return self.head is None
'''

LENA = '''import sys


class Element:
    __slots__ = ("data", "link")

    def __init__(self, data, link=None):
        self.data = data
        self.link = link


class Sequence:
    """Keeps both ends so adding at the back is constant time."""

    def __init__(self, iterable=()):
        self.first = self.last = None
        self.count = 0
        for x in iterable:
            self.add_back(x)

    def add_back(self, x):
        e = Element(x)
        if not self.first:
            self.first = self.last = e
        else:
            self.last.link = e
            self.last = e
        self.count += 1

    def reverse_recursive(self):
        def go(e, acc):
            if e is None:
                return acc
            rest = e.link
            e.link = acc
            return go(rest, e)
        self.last = self.first
        self.first = go(self.first, None)

    def __iter__(self):
        e = self.first
        while e:
            yield e.data
            e = e.link

    def __len__(self):
        return self.count

    def drop(self, x):
        if self.first is None:
            return False
        if self.first.data == x:
            self.first = self.first.link
            self.count -= 1
            return True
        e = self.first
        while e.link and e.link.data != x:
            e = e.link
        if e.link:
            if e.link is self.last:
                self.last = e
            e.link = e.link.link
            self.count -= 1
            return True
        return False
'''

OMAR = '''from collections import deque


class Cursor:
    def __init__(self, value, nxt=None):
        self.value, self.nxt = value, nxt


class Roster:
    def __init__(self):
        self.root = None

    def insert_sorted(self, value):
        if self.root is None or value <= self.root.value:
            self.root = Cursor(value, self.root)
            return
        c = self.root
        while c.nxt is not None and c.nxt.value < value:
            c = c.nxt
        c.nxt = Cursor(value, c.nxt)

    def middle(self):
        slow = fast = self.root
        while fast and fast.nxt:
            slow, fast = slow.nxt, fast.nxt.nxt
        return slow.value if slow else None

    def has_cycle(self):
        seen = set()
        c = self.root
        while c:
            if id(c) in seen:
                return True
            seen.add(id(c))
            c = c.nxt
        return False

    def to_deque(self):
        d = deque()
        c = self.root
        while c:
            d.append(c.value)
            c = c.nxt
        return d
'''

ESSAY_A = """Sorting algorithms arrange the elements of a list in a defined order. Merge sort divides the input into two halves, sorts each half recursively and then merges the sorted halves into a single ordered sequence. Its running time is proportional to n log n in the best, average and worst cases, which makes it a dependable choice when predictable performance matters more than memory use.

Quick sort also follows a divide and conquer approach but partitions the array around a pivot element so that smaller values end up on one side and larger values on the other. In practice it is often faster than merge sort because it sorts in place and has excellent cache behaviour, although a poor choice of pivot can degrade it to quadratic time."""

ESSAY_B = """In my own words, sorting is about putting things in order. Bubble sort repeatedly swaps neighbouring items that are in the wrong order until nothing moves any more, which is easy to understand but slow on large inputs.

Merge sort divides the input into two halves, sorts each half recursively and then merges the sorted halves into a single ordered sequence. Its running time is proportional to n log n in the best, average and worst cases, which makes it a dependable choice when predictable performance matters more than memory use. I would use it for large data sets."""

ESSAY_C = """A sorting algorithm puts the items of a collection into order. Insertion sort builds the result one element at a time, shifting larger elements to the right, and is very quick on lists that are already nearly sorted. Heap sort uses a binary heap to repeatedly extract the largest item, giving guaranteed n log n time with constant extra space."""


def main(app=None):
    app = app or create_app()
    db = connect(app.config["DATABASE"])
    if db.execute("SELECT 1 FROM departments WHERE code='CS'").fetchone():
        print("Demo data already loaded.")
        return
    pw = generate_password_hash("password123")
    db.execute("INSERT INTO departments(code,name) VALUES('CS','Computer Science')")
    dept = db.execute("SELECT id FROM departments WHERE code='CS'").fetchone()[0]

    def user(role, uid, name, email):
        return db.execute(
            "INSERT INTO users(role,username,full_name,email,password_hash,department_id,created_at) "
            "VALUES(?,?,?,?,?,?,?)", (role, uid, name, email, pw, dept, now())).lastrowid

    lec = user("lecturer", "EMP-001", "Dr. Evelyn Reed", "e.reed@example.edu")
    students = {k: user("student", sid, name, k + "@example.edu") for k, sid, name in [
        ("sarah", "CS-21B-45", "Sarah Chen"), ("mike", "CS-21B-48", "Mike Ross"),
        ("priya", "CS-21B-52", "Priya Nair"), ("tomas", "CS-21B-57", "Tomas Berg"),
        ("lena", "CS-21B-61", "Lena Fischer"), ("omar", "CS-21B-64", "Omar Haddad"),
        ("hannah", "CS-21B-70", "Hannah Wells")]}
    course = db.execute("INSERT INTO courses(code,title,department_id,lecturer_id) VALUES('CS210','Data Structures',?,?)",
                        (dept, lec)).lastrowid
    up = app.config["UPLOAD_FOLDER"]
    os.makedirs(os.path.join(up, "instructions"), exist_ok=True)
    os.makedirs(os.path.join(up, "submissions"), exist_ok=True)

    def write(sub, text, ext):
        path = os.path.join(up, sub, uuid.uuid4().hex + "." + ext)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    starter = write("instructions", STARTER, "py")
    a1 = db.execute(
        "INSERT INTO assignments(course_id,title,description,instruction_name,instruction_path,deadline,allow_late,"
        "show_feedback,threshold,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (course, "Assignment 3: Linked Lists",
         "Implement a singly linked list with append, prepend, remove, find, reverse and to_list.\nUse the starter Node class.",
         "linked_list_starter.py", starter, "2027-01-31 23:59", 1, 1, 40, lec, now())).lastrowid
    a2 = db.execute(
        "INSERT INTO assignments(course_id,title,description,deadline,show_feedback,threshold,created_by,created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (course, "Essay: Sorting Algorithms", "Write 300 words comparing two sorting algorithms.",
         "2027-02-14 23:59", 0, 40, lec, now())).lastrowid

    def submit(aid, who, text, ext, fname):
        path = write("submissions", text, ext)
        db.execute("INSERT INTO submissions(assignment_id,student_id,submitted_at,filename,stored_path,scan_status)"
                   " VALUES(?,?,?,?,?, 'queued')", (aid, students[who], now(), fname, path))

    for who in ("sarah", "mike", "priya", "tomas"):
        code = BASE.format(**NAMES[who])
        if who == "tomas":
            code += TOMAS_EXTRA
        if who == "priya":                       # reorder: move reverse() to the end
            head, rest = code.split("    def invert(self):")
            body, tail = rest.split("    def locate(self")
            code = head + "    def locate(self" + tail + "\n    def invert(self):" + body
        submit(a1, who, code, "py", "linked_list_%s.py" % who)
    submit(a1, "lena", LENA, "py", "lists_lena.py")
    submit(a1, "omar", OMAR, "py", "roster.py")
    submit(a2, "sarah", ESSAY_A, "txt", "sorting_essay.txt")
    submit(a2, "hannah", ESSAY_B, "txt", "essay_hannah.txt")
    submit(a2, "omar", ESSAY_C, "txt", "omar_sorting.txt")
    db.commit()
    db.close()

    worker.kick(120)    # wakes the background thread, or scans right here when there is none
    print("Queued 9 submissions; scanning them ...")
    check = connect(app.config["DATABASE"])
    for _ in range(120):
        left = check.execute("SELECT COUNT(*) FROM submissions WHERE scan_status IN ('queued','processing')").fetchone()[0]
        if not left:
            break
        time.sleep(0.5)
    print("Done. Log in as lecturer EMP-001 / password123 (students CS-21B-45 ... use the same password).")


if __name__ == "__main__":
    sys.exit(main())
