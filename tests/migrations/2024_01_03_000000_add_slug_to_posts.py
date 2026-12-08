from snakeorm.migrations import Migration
from snakeorm.schema import string

class AddSlugToPosts(Migration):
    table = 'posts'
    columns = {'slug': string(100).nullable()}
