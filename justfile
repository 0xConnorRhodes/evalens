install:
    uv tool install --editable .

remove:
    echo "y" | fj --host git.example.com repo delete connor/test
    cd .. && trash test
