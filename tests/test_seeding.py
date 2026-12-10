"""Seeder.call / callWith / callOnce / callSilent and WithoutModelEvents."""

from venomorm import Model, Schema, Seeder, WithoutModelEvents


class Fruit(Model):
    fillable = ["name"]
    seen: list = []


Fruit.creating(lambda fruit: Fruit.seen.append(fruit.name))


def makeTable():
    with Schema.create("fruits") as table:
        table.id()
        table.string("name")
        table.timestamps()


class AppleSeeder(Seeder):
    def run(this, count=1):
        for number in range(count):
            Fruit.create({"name": f"apple {number}"})


class QuietSeeder(Seeder, WithoutModelEvents):
    def run(this):
        Fruit.create({"name": "quiet"})


class DatabaseSeeder(Seeder):
    def run(this):
        this.callWith(AppleSeeder, {"count": 2})
        this.callOnce(AppleSeeder)
        this.callOnce(AppleSeeder)
        this.call(QuietSeeder)


def test_call_with_call_once_and_without_model_events():
    makeTable()
    Fruit.seen.clear()
    Seeder.forgetCalledOnce()
    DatabaseSeeder()()
    names = Fruit.orderBy("id").pluck("name").all()
    assert names == ["apple 0", "apple 1", "apple 0", "quiet"]
    assert Fruit.seen == ["apple 0", "apple 1", "apple 0"]


def test_messages_go_to_the_command_unless_silent():
    makeTable()

    class Recorder:
        def __init__(this):
            this.lines = []

        def comment(this, text):
            this.lines.append(text)

        def info(this, text):
            this.lines.append(text)

    recorder = Recorder()
    seeder = DatabaseSeeder()
    seeder.command = recorder
    seeder.call(AppleSeeder)
    seeder.callSilent(AppleSeeder)
    assert recorder.lines == ["Seeding: AppleSeeder", "Seeded:  AppleSeeder"]
