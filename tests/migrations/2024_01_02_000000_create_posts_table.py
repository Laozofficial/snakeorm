from venomorm.migrations import Migration
from venomorm.schema import Schema


class CreatePostsTable(Migration):
    def up(this):
        with Schema.create('posts') as table:
            table.id()
            table.foreignId('user_id').constrained().cascadeOnDelete()
            table.string('title')
            table.text('body').nullable()
            table.boolean('published').default(False)
            table.enum('status', ['draft', 'live'])
            table.decimal('price', 10, 2).default(0)
            table.json('meta').nullable()
            table.timestamps()
            table.softDeletes()
            table.index(['user_id', 'published'])

    def down(this):
        Schema.dropIfExists('posts')
