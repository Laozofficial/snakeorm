from venomorm.migrations import Migration
from venomorm.schema import string


class AddSlugToPosts(Migration):
    table = 'posts'
    columns = {'slug': string(100).nullable()}
