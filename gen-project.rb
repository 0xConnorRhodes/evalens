require 'csv'
require 'fzf'
require 'pry'

input_file = 'input.csv'

db = []
CSV.foreach('db.csv', headers: true) do |row|
  db << row.to_h.transform_keys(&:downcase)
end

data = []
CSV.foreach(input_file, headers: true) do |row|
  data << row.to_h
    .reject { |key,_| key.nil? }
    .transform_keys(&:downcase)
end

keys_arr = data.first.keys
# keys_filter = fzf(keys_arr, '-m')
keys_filter = %w[manufacturer model]
data = data.map do |hash|
  hash.slice(*keys_filter)
end

data.uniq!

# custom
data.map! do |hash|
  hash["model"] = hash["model"].gsub("#{hash['manufacturer']} ", "")
  hash
end
# end custom

# temp
# known = data.select do |data_item|
#   db.any? do |db_item|
#     data_item['manufacturer'] == db_item['manufacturer'] &&
#     data_item['model'] == db_item['model']
#   end
# end
# end temp

CSV.open('project.csv', 'w') do |csv|
  csv << data.first.keys.map(&:upcase)
  data.each do |hash|
    csv << hash.values
  end
end

# binding.pry
